/* keytrap v2：AES 密钥捕获器
 *
 * 两种断点模式：
 *   hw（默认，推荐）：x86 硬件执行断点（debug 寄存器 DR0-DR3）。
 *     优点：完全不改进程内存——不受微信可能的 .text 反篡改自检影响，
 *     无跨核自修改代码竞态（int3 模式在实例2实测导致微信崩溃退出）。
 *     每线程最多 4 个断点，只 hook EVP_CIPHER 定位出的 aes init 函数。
 *   int3：经典 int3 补丁（靶标验证用）。
 *
 * 锚点：数据段中 EVP_CIPHER 静态结构体（nid/block/key_len/iv_len 常量特征），
 * 取相邻代码指针中的第一个 = aes_init_key（1.1.1 在 offset 24，3.x 在 32）。
 * 断点命中时 RSI 即密钥指针。
 * 关键事实（lan-72 实测）：OpenSSL 1.1.1 静态链接下 EVP aes-cbc 走 vpaes
 * （无 AESKEYGENASSIST），AESKEYGENASSIST 特征只覆盖 aesni 直连路径。
 *
 * 用法: keytrap <pid> <binary> <outfile> [hw|int3]
 * 线程安全：PTRACE_SEIZE 全部线程 + TRACECLONE + 周期轮询兜底；
 * 新线程挂接时立即设置 DR 寄存器。SIGINT/SIGTERM 清理后 DETACH。
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <signal.h>
#include <errno.h>
#include <unistd.h>
#include <fcntl.h>
#include <dirent.h>
#include <time.h>
#include <stddef.h>
#include <sys/ptrace.h>
#include <sys/wait.h>
#include <sys/user.h>
#include <sys/uio.h>

#define MAXBP 8
static struct { uint64_t addr; int kind; int key_len;
                long orig_word; int armed; } bps[MAXBP];
static int nbp;
static int traced[1048576];
static int ntraced;
static volatile int stop_flag;
static FILE *outf;
static int target_pid;
static int nkeys_logged;
static int hw_mode = 1;

static void log_key(int bits, uint64_t site, const uint8_t *key) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    if (!outf) return;
    fprintf(outf, "%ld.%03ld bits=%d site=0x%lx key=", ts.tv_sec, ts.tv_nsec / 1000000,
            bits, (unsigned long)site);
    for (int i = 0; i < bits / 8; i++) fprintf(outf, "%02x", key[i]);
    fprintf(outf, "\n");
    fflush(outf);
    fprintf(stderr, "KEY bits=%d site=0x%lx ", bits, (unsigned long)site);
    for (int i = 0; i < bits / 8; i++) fprintf(stderr, "%02x", key[i]);
    fprintf(stderr, "\n");
}

static int find_bp(uint64_t addr) {
    for (int i = 0; i < nbp; i++)
        if (bps[i].addr == addr) return i;
    return -1;
}

static int read_mem(int pid, uint64_t addr, void *buf, size_t len) {
    struct iovec l = { buf, len }, r = { (void *)addr, len };
    ssize_t n = process_vm_readv(pid, &l, 1, &r, 1, 0);
    return n == (ssize_t)len ? 0 : -1;
}
static int write_mem(int pid, uint64_t addr, void *buf, size_t len) {
    struct iovec l = { buf, len }, r = { (void *)addr, len };
    ssize_t n = process_vm_writev(pid, &l, 1, &r, 1, 0);
    return n == (ssize_t)len ? 0 : -1;
}

/* ---- int3 模式 ---- */
static int bp_read_word(int pid, uint64_t addr, long *word) {
    errno = 0;
    long w = ptrace(PTRACE_PEEKTEXT, pid, (void *)(addr & ~7UL), 0);
    if (w == -1 && errno) return -1;
    *word = w;
    return 0;
}
static int bp_write_word(int pid, uint64_t addr, long word) {
    if (ptrace(PTRACE_POKETEXT, pid, (void *)(addr & ~7UL), (void *)word) < 0) {
        fprintf(stderr, "keytrap: POKETEXT 0x%lx: %s\n", (unsigned long)(addr & ~7UL), strerror(errno));
        return -1;
    }
    return 0;
}
static int bp_arm(int i) {
    long word;
    if (bp_read_word(target_pid, bps[i].addr, &word) < 0) return -1;
    bps[i].orig_word = word;
    uint8_t *p = (uint8_t *)&word;
    p[bps[i].addr & 7] = 0xcc;
    if (bp_write_word(target_pid, bps[i].addr, word) < 0) return -1;
    bps[i].armed = 1;
    return 0;
}
static int bp_disarm(int i) {
    if (!bps[i].armed) return 0;
    if (bp_write_word(target_pid, bps[i].addr, bps[i].orig_word) < 0) return -1;
    bps[i].armed = 0;
    return 0;
}

/* ---- hw 断点模式：DR0-DR3 设到每个线程 ---- */
static int set_drs(int tid) {
    unsigned long dr7 = 0;
    for (int i = 0; i < nbp && i < 4; i++) {
        if (ptrace(PTRACE_POKEUSER, tid, (void *)(offsetof(struct user, u_debugreg) + i * sizeof(unsigned long)),
                   (void *)bps[i].addr) < 0) {
            fprintf(stderr, "keytrap: set DR%d tid=%d: %s\n", i, tid, strerror(errno));
            return -1;
        }
        dr7 |= 1UL << (2 * i);   /* Ln 本地启用；RW/LEN=00 即执行断点 */
    }
    if (nbp > 4) fprintf(stderr, "keytrap: WARNING %d sites > 4 DR slots\n", nbp);
    if (ptrace(PTRACE_POKEUSER, tid, (void *)(offsetof(struct user, u_debugreg) + 7 * sizeof(unsigned long)),
               (void *)dr7) < 0) {
        fprintf(stderr, "keytrap: set DR7 tid=%d: %s\n", tid, strerror(errno));
        return -1;
    }
    return 0;
}
static int clear_drs(int tid) {
    ptrace(PTRACE_POKEUSER, tid, (void *)(offsetof(struct user, u_debugreg) + 7 * sizeof(unsigned long)), (void *)0);
    return 0;
}

static void cleanup(void) {
    if (!hw_mode)
        for (int i = 0; i < nbp; i++)
            bp_disarm(i);
    for (int tid = 0; tid < 1048576; tid++) {
        if (traced[tid]) {
            if (hw_mode) clear_drs(tid);
            ptrace(PTRACE_DETACH, tid, 0, 0);
            traced[tid] = 0;
        }
    }
    fprintf(stderr, "keytrap: cleanup done (%d sites, %d keys logged)\n", nbp, nkeys_logged);
}

static void on_signal(int sig) { (void)sig; stop_flag = 1; }

/* AESKEYGENASSIST 特征（仅 int3 模式使用） */
static int find_aeskeygen_sites(int pid, const char *binpath) {
    char mapsp[64];
    snprintf(mapsp, sizeof mapsp, "/proc/%d/maps", pid);
    FILE *f = fopen(mapsp, "r");
    if (!f) return -1;
    char line[1024];
    int total = 0;
    while (fgets(line, sizeof line, f)) {
        uint64_t a, b;
        char perms[8], path[512];
        path[0] = 0;
        int n = sscanf(line, "%lx-%lx %7s %*s %*s %*s %511s", &a, &b, perms, path);
        if (n < 4 || perms[0] != 'r' || perms[2] != 'x') continue;
        if (!strstr(path, binpath) || strstr(path, ".so")) continue;
        size_t len = b - a;
        uint8_t *buf = malloc(len);
        if (read_mem(pid, a, buf, len) < 0) { free(buf); continue; }
        for (size_t i = 0; i + 4 <= len; i++)
            if (buf[i] == 0x66 && buf[i+1] == 0x0f && buf[i+2] == 0x3a && buf[i+3] == 0xdf) {
                total++;
                if (nbp < MAXBP) {
                    bps[nbp].addr = a + i;
                    bps[nbp].kind = 0;
                    nbp++;
                }
            }
        free(buf);
    }
    fclose(f);
    fprintf(stderr, "keytrap: %d AESKEYGENASSIST sites\n", total);
    return 0;
}

/* ---- EVP_CIPHER 结构体锚点 ---- */
static const struct { int nid, key_len, iv_len; } EVP_AES[] = {
    {419, 16, 16}, {423, 24, 16}, {427, 32, 16},   /* aes-128/192/256-cbc */
    {906, 32, 12},                                  /* aes-256-gcm */
};
static struct { uint64_t addr; int key_len; } evp_inits[32];
static int nevp;
static struct { uint64_t lo, hi; } exec_rng[64];
static int nexec;

static int is_exec_ptr(uint64_t p) {
    if (p < 0x10000) return 0;
    for (int i = 0; i < nexec; i++)
        if (p >= exec_rng[i].lo && p < exec_rng[i].hi) return 1;
    return 0;
}

static int find_evp_inits(int pid, const char *binpath) {
    char mapsp[64];
    snprintf(mapsp, sizeof mapsp, "/proc/%d/maps", pid);
    FILE *f = fopen(mapsp, "r");
    if (!f) return -1;
    char line[1024];
    while (fgets(line, sizeof line, f)) {
        uint64_t a, b;
        char perms[8], path[512];
        path[0] = 0;
        int n = sscanf(line, "%lx-%lx %7s %*s %*s %*s %511s", &a, &b, perms, path);
        if (n < 4 || !strstr(path, binpath) || strstr(path, ".so")) continue;
        if (perms[2] == 'x' && nexec < 64) { exec_rng[nexec].lo = a; exec_rng[nexec++].hi = b; }
    }
    rewind(f);
    while (fgets(line, sizeof line, f) && nevp < 32) {
        uint64_t a, b;
        char perms[8], path[512];
        path[0] = 0;
        int n = sscanf(line, "%lx-%lx %7s %*s %*s %*s %511s", &a, &b, perms, path);
        if (n < 4 || perms[0] != 'r' || perms[2] == 'x') continue;
        if (!strstr(path, binpath) || strstr(path, ".so")) continue;
        size_t len = b - a;
        if (len > 512UL * 1024 * 1024) continue;
        uint8_t *buf = malloc(len);
        if (read_mem(pid, a, buf, len) < 0) { free(buf); continue; }
        for (size_t i = 0; i + 48 <= len && nevp < 32; i++) {
            int nid = *(int32_t *)(buf + i);
            int blk = *(int32_t *)(buf + i + 4);
            int kl = *(int32_t *)(buf + i + 8);
            int ivl = *(int32_t *)(buf + i + 12);
            for (unsigned k = 0; k < sizeof(EVP_AES) / sizeof(EVP_AES[0]); k++) {
                if (nid != EVP_AES[k].nid || blk != 16 || kl != EVP_AES[k].key_len || ivl != EVP_AES[k].iv_len)
                    continue;
                uint64_t p24 = *(uint64_t *)(buf + i + 24);
                uint64_t p32 = *(uint64_t *)(buf + i + 32);
                uint64_t p40 = *(uint64_t *)(buf + i + 40);
                uint64_t init = 0;
                if (is_exec_ptr(p24) && is_exec_ptr(p32)) init = p24;       /* 1.1.1 */
                else if (is_exec_ptr(p32) && is_exec_ptr(p40)) init = p32;  /* 3.x */
                if (!init) continue;
                int dup = 0;
                for (int j = 0; j < nevp; j++)
                    if (evp_inits[j].addr == init) { dup = 1; break; }
                if (!dup) {
                    evp_inits[nevp].addr = init;
                    evp_inits[nevp].key_len = EVP_AES[k].key_len;
                    nevp++;
                    fprintf(stderr, "keytrap: EVP_CIPHER nid=%d key=%d -> init 0x%lx\n",
                            nid, EVP_AES[k].key_len, (unsigned long)init);
                }
            }
        }
        free(buf);
    }
    fclose(f);
    return 0;
}

/* keep_stopped=1: SEIZE+INTERRUPT 后保持停止 */
static int attach_thread(int tid, int keep_stopped) {
    if (tid <= 0 || tid >= 1048576 || traced[tid]) return 0;
    if (ptrace(PTRACE_SEIZE, tid, 0, PTRACE_O_TRACECLONE) < 0) {
        if (errno != ESRCH) fprintf(stderr, "keytrap: seize %d: %s\n", tid, strerror(errno));
        return -1;
    }
    if (ptrace(PTRACE_INTERRUPT, tid, 0, 0) < 0) {
        if (errno != ESRCH) fprintf(stderr, "keytrap: interrupt %d: %s\n", tid, strerror(errno));
        return -1;
    }
    int st;
    if (waitpid(tid, &st, __WALL) < 0) return -1;
    if (!WIFSTOPPED(st)) return -1;
    traced[tid] = 1;
    ntraced++;
    if (hw_mode) set_drs(tid);
    if (!keep_stopped)
        ptrace(PTRACE_CONT, tid, 0, 0);
    return 0;
}

static void attach_all_threads(int pid, int keep_stopped) {
    char path[64];
    snprintf(path, sizeof path, "/proc/%d/task", pid);
    DIR *d = opendir(path);
    if (!d) return;
    struct dirent *e;
    while ((e = readdir(d)))
        attach_thread(atoi(e->d_name), keep_stopped);
    closedir(d);
}

static void cont_all_traced(void) {
    for (int tid = 0; tid < 1048576; tid++)
        if (traced[tid])
            ptrace(PTRACE_CONT, tid, 0, 0);
}

/* 运行时补丁：把 is_being_traced 改为 xor eax,eax; ret（反调试失效）。
 * patch_va 为该函数的 ELF VA；运行时地址 = ELF 头映射基址 + VA（PIE bias）。 */
static void apply_patch(uint64_t patch_va) {
    /* 找 /proc/<pid>/maps 中 path 匹配主二进制且内容以 \x7fELF 开头的最低映射 */
    char mapsp[64];
    snprintf(mapsp, sizeof mapsp, "/proc/%d/maps", target_pid);
    FILE *f = fopen(mapsp, "r");
    if (!f) return;
    char line[1024];
    uint64_t bias = 0;
    while (fgets(line, sizeof line, f)) {
        uint64_t a, b;
        char perms[8], path[512];
        path[0] = 0;
        if (sscanf(line, "%lx-%lx %7s %*s %*s %*s %511s", &a, &b, perms, path) < 4) continue;
        if (!strstr(path, "/opt/wechat/wechat") || strstr(path, ".so")) continue;
        uint8_t magic[4];
        if (read_mem(target_pid, a, magic, 4) == 0 && magic[0] == 0x7f &&
            magic[1] == 'E' && magic[2] == 'L' && magic[3] == 'F') {
            bias = a;
            break;
        }
    }
    fclose(f);
    if (!bias) { fprintf(stderr, "keytrap: patch: ELF base not found\n"); return; }
    uint64_t rt = bias + patch_va;
    /* 读改写对齐字，写入 31 c0 c3 */
    uint8_t code[3] = {0x31, 0xc0, 0xc3};
    uint64_t aligned = rt & ~7UL;
    long word;
    if (bp_read_word(target_pid, aligned, &word) < 0) {
        fprintf(stderr, "keytrap: patch PEEK 0x%lx: %s\n", (unsigned long)rt, strerror(errno));
        return;
    }
    uint8_t *p = (uint8_t *)&word;
    for (int i = 0; i < 3; i++) p[(rt & 7) + i] = code[i];
    if (bp_write_word(target_pid, aligned, word) == 0)
        fprintf(stderr, "keytrap: PATCHED is_being_traced at 0x%lx (bias=0x%lx)\n",
                (unsigned long)rt, (unsigned long)bias);
}

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: keytrap <pid> <binary> <outfile> [hw|int3] [patch:<va>]\n");
        return 1;
    }
    target_pid = atoi(argv[1]);
    const char *binpath = argv[2];
    outf = fopen(argv[3], "a");
    if (!outf) { perror("outfile"); return 1; }
    uint64_t patch_va = 0;
    if (argc > 4 && !strcmp(argv[4], "int3")) hw_mode = 0;
    if (argc > 5 && !strncmp(argv[5], "patch:", 6)) {
        patch_va = strtoull(argv[5] + 6, NULL, 16);
    } else if (argc > 5 && nbp < MAXBP) {   /* 手动站点（hex，调试/DR 机制验证用） */
        uint64_t man = strtoull(argv[5], NULL, 16);
        if (man) {
            bps[nbp].addr = man;
            bps[nbp].kind = 2;   /* 仅计数 */
            nbp++;
            fprintf(stderr, "keytrap: manual site 0x%lx\n", (unsigned long)man);
        }
    }

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    signal(SIGPIPE, SIG_IGN);

    find_evp_inits(target_pid, binpath);
    for (int k = 0; k < nevp && nbp < MAXBP; k++) {
        bps[nbp].addr = evp_inits[k].addr;
        bps[nbp].kind = 1;
        bps[nbp].key_len = evp_inits[k].key_len;
        nbp++;
    }
    if (!hw_mode) {
        find_aeskeygen_sites(target_pid, binpath);
    } else if (nbp > 4) {
        /* DR 槽只有 4 个：优先 key_len 大的（aes-256） */
        static uint8_t tmp[sizeof(bps[0])];
        for (int i = 0; i < nbp; i++)
            for (int j = i + 1; j < nbp; j++)
                if (bps[j].key_len > bps[i].key_len) {
                    memcpy(tmp, &bps[i], sizeof(bps[0]));
                    memcpy(&bps[i], &bps[j], sizeof(bps[0]));
                    memcpy(&bps[j], tmp, sizeof(bps[0]));
                }
        nbp = 4;
    }
    if (nbp == 0) { fprintf(stderr, "keytrap: no breakpoint sites\n"); return 1; }
    fprintf(stderr, "keytrap: %d sites (mode=%s)\n", nbp, hw_mode ? "hw" : "int3");

    attach_all_threads(target_pid, 1);
    fprintf(stderr, "keytrap: %d threads seized & stopped\n", ntraced);

    int narmed = 0;
    if (hw_mode) {
        narmed = nbp;   /* DR 已随线程挂接设置 */
    } else {
        for (int i = 0; i < nbp; i++)
            if (bp_arm(i) == 0) narmed++;
    }
    fprintf(stderr, "keytrap: armed %d/%d sites, watching...\n", narmed, nbp);
    if (patch_va) apply_patch(patch_va);
    int ntraps = 0;
    cont_all_traced();
    fprintf(stderr, "keytrap: all threads resumed\n");

    while (!stop_flag) {
        int st;
        int tid = waitpid(-1, &st, __WALL | WNOHANG);
        if (tid == 0) {
            usleep(50000);
            attach_all_threads(target_pid, 0);
            continue;
        }
        if (tid < 0) { if (errno == EINTR) continue; break; }

        if (WIFEXITED(st) || WIFSIGNALED(st)) {
            if (tid < 1048576) traced[tid] = 0;
            continue;
        }
        if (!WIFSTOPPED(st)) continue;

        int sig = WSTOPSIG(st);
        unsigned int event = (unsigned int)st >> 16;

        if (event == PTRACE_EVENT_CLONE || event == PTRACE_EVENT_EXIT) {
            ptrace(PTRACE_CONT, tid, 0, 0);
            continue;
        }
        if (sig != SIGTRAP && sig != (SIGTRAP | 0x80)) {
            fprintf(stderr, "keytrap: tid=%d stop sig=%d event=%u\n", tid, sig, event);
            ptrace(PTRACE_CONT, tid, 0, (sig == SIGSTOP) ? 0 : sig);
            continue;
        }

        struct user_regs_struct regs;
        if (ptrace(PTRACE_GETREGS, tid, 0, &regs) < 0) {
            ptrace(PTRACE_CONT, tid, 0, 0);
            continue;
        }
        uint64_t at = hw_mode ? regs.rip : regs.rip - 1;
        int bi = find_bp(at);
        if (bi < 0) {
            ptrace(PTRACE_CONT, tid, 0, 0);
            continue;
        }
        ntraps++;

        /* kind=0: ESI=bits, RDI=userKey；kind=1: RSI=key（统一读 32B：
         * EVP 结构体的 key_len 可能低估实际密钥长度，验证环节自行过滤） */
        int bits = bps[bi].kind == 0 ? (int)regs.rsi : 256;
        uint64_t kaddr = bps[bi].kind == 0 ? regs.rdi : regs.rsi;
        if (bits == 128 || bits == 192 || bits == 256) {
            uint8_t key[32];
            int rdlen = bits / 8;
            if (read_mem(target_pid, kaddr, key, rdlen) == 0) {
                log_key(bits, bps[bi].addr, key);
                nkeys_logged++;
            } else {
                fprintf(stderr, "keytrap: hit site=0x%lx tid=%d key read failed: %s\n",
                        (unsigned long)bps[bi].addr, tid, strerror(errno));
            }
        }

        if (hw_mode) {
            /* RF 标志：本次指令执行跳过 debug 异常，继续运行 */
            regs.eflags |= 0x10000;
            ptrace(PTRACE_SETREGS, tid, 0, &regs);
            ptrace(PTRACE_CONT, tid, 0, 0);
        } else {
            bp_disarm(bi);
            regs.rip -= 1;
            ptrace(PTRACE_SETREGS, tid, 0, &regs);
            ptrace(PTRACE_SINGLESTEP, tid, 0, 0);
            int st2;
            waitpid(tid, &st2, __WALL);
            if (WIFEXITED(st2)) { if (tid < 1048576) traced[tid] = 0; continue; }
            bp_arm(bi);
            ptrace(PTRACE_CONT, tid, 0, 0);
        }
    }

    cleanup();
    fprintf(stderr, "keytrap: total %d breakpoint hits, %d keys logged\n", ntraps, nkeys_logged);
    fclose(outf);
    return 0;
}
