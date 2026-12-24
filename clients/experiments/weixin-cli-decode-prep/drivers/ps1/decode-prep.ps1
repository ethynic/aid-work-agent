param()
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
. (Join-Path $PSScriptRoot '_common.ps1')
Add-Type -AssemblyName System.Security
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;

namespace WeixinDecodePrep
{
    public sealed class Aes256
    {
        static readonly byte[] SBOX = new byte[256]
        {
            0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76,
            0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0, 0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0,
            0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
            0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75,
            0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0, 0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84,
            0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
            0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8,
            0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5, 0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2,
            0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
            0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb,
            0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c, 0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79,
            0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
            0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a,
            0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e, 0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e,
            0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
            0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16
        };
        static readonly byte[] SI = new byte[256];
        static readonly uint[] T0 = new uint[256];
        static readonly uint[] T1 = new uint[256];
        static readonly uint[] T2 = new uint[256];
        static readonly uint[] T3 = new uint[256];
        static readonly uint[] M9 = new uint[256];
        static readonly uint[] MB = new uint[256];
        static readonly uint[] MD = new uint[256];
        static readonly uint[] ME = new uint[256];
        readonly uint[] w = new uint[60];

        static Aes256()
        {
            for (int i = 0; i < 256; i++) SI[SBOX[i]] = (byte)i;
            for (int x = 0; x < 256; x++)
            {
                int x2 = Mul(x, 2);
                int x4 = Mul(x2, 2);
                int x8 = Mul(x4, 2);
                M9[x] = (uint)(x8 ^ x);
                MB[x] = (uint)(x8 ^ x2 ^ x);
                MD[x] = (uint)(x8 ^ x4 ^ x);
                ME[x] = (uint)(x8 ^ x4 ^ x2);
            }
            for (int x = 0; x < 256; x++)
            {
                byte s = SI[x];
                T0[x] = (ME[s] << 24) | (M9[s] << 16) | (MD[s] << 8) | MB[s];
                T1[x] = (MB[s] << 24) | (ME[s] << 16) | (M9[s] << 8) | MD[s];
                T2[x] = (MD[s] << 24) | (MB[s] << 16) | (ME[s] << 8) | M9[s];
                T3[x] = (M9[s] << 24) | (MD[s] << 16) | (MB[s] << 8) | ME[s];
            }
        }

        static int Mul(int a, int b)
        {
            int r = 0;
            while (b != 0)
            {
                if ((b & 1) != 0) r ^= a;
                a <<= 1;
                if ((a & 0x100) != 0) a ^= 0x11b;
                b >>= 1;
            }
            return r & 0xff;
        }

        static uint Sub(uint x)
        {
            return ((uint)SBOX[x >> 24] << 24) | ((uint)SBOX[(x >> 16) & 255] << 16) | ((uint)SBOX[(x >> 8) & 255] << 8) | (uint)SBOX[x & 255];
        }

        static uint MixInv(uint a)
        {
            uint a0 = a >> 24, a1 = (a >> 16) & 255, a2 = (a >> 8) & 255, a3 = a & 255;
            return ((ME[a0] << 24) | (ME[a1] << 16) | (ME[a2] << 8) | ME[a3])
                ^ ((MB[a1] << 24) | (MB[a2] << 16) | (MB[a3] << 8) | MB[a0])
                ^ ((MD[a2] << 24) | (MD[a3] << 16) | (MD[a0] << 8) | MD[a1])
                ^ ((M9[a3] << 24) | (M9[a0] << 16) | (M9[a1] << 8) | M9[a2]);
        }

        void Expand(byte[] key)
        {
            for (int i = 0; i < 8; i++)
            {
                w[i] = ((uint)key[4 * i] << 24) | ((uint)key[4 * i + 1] << 16) | ((uint)key[4 * i + 2] << 8) | key[4 * i + 3];
            }
            byte rcon = 1;
            for (int i = 8; i < 60; i++)
            {
                uint t = w[i - 1];
                if ((i & 7) == 0)
                {
                    t = Sub((t << 8) | (t >> 24)) ^ ((uint)rcon << 24);
                    rcon = (byte)((rcon << 1) ^ ((rcon & 0x80) != 0 ? 0x1b : 0));
                }
                else if ((i & 7) == 4)
                {
                    t = Sub(t);
                }
                w[i] = w[i - 8] ^ t;
            }
        }

        public bool Open(byte[] key, byte[] iv, byte[] ct)
        {
            Expand(key);
            uint t0 = ((uint)ct[0] << 24) | ((uint)ct[1] << 16) | ((uint)ct[2] << 8) | ct[3];
            uint t1 = ((uint)ct[4] << 24) | ((uint)ct[5] << 16) | ((uint)ct[6] << 8) | ct[7];
            uint t2 = ((uint)ct[8] << 24) | ((uint)ct[9] << 16) | ((uint)ct[10] << 8) | ct[11];
            uint t3 = ((uint)ct[12] << 24) | ((uint)ct[13] << 16) | ((uint)ct[14] << 8) | ct[15];
            t0 ^= w[56];
            t1 ^= w[57];
            t2 ^= w[58];
            t3 ^= w[59];
            for (int r = 13; r >= 1; r--)
            {
                uint u0 = T0[t0 >> 24] ^ T1[(t3 >> 16) & 255] ^ T2[(t2 >> 8) & 255] ^ T3[t1 & 255] ^ MixInv(w[4 * r]);
                uint u1 = T0[t1 >> 24] ^ T1[(t0 >> 16) & 255] ^ T2[(t3 >> 8) & 255] ^ T3[t2 & 255] ^ MixInv(w[4 * r + 1]);
                uint u2 = T0[t2 >> 24] ^ T1[(t1 >> 16) & 255] ^ T2[(t0 >> 8) & 255] ^ T3[t3 & 255] ^ MixInv(w[4 * r + 2]);
                uint u3 = T0[t3 >> 24] ^ T1[(t2 >> 16) & 255] ^ T2[(t1 >> 8) & 255] ^ T3[t0 & 255] ^ MixInv(w[4 * r + 3]);
                t0 = u0;
                t1 = u1;
                t2 = u2;
                t3 = u3;
            }
            uint o0 = ((uint)SI[t0 >> 24] << 24) | ((uint)SI[(t3 >> 16) & 255] << 16) | ((uint)SI[(t2 >> 8) & 255] << 8) | SI[t1 & 255];
            uint o1 = ((uint)SI[t1 >> 24] << 24) | ((uint)SI[(t0 >> 16) & 255] << 16) | ((uint)SI[(t3 >> 8) & 255] << 8) | SI[t2 & 255];
            uint p0 = o0 ^ w[0] ^ (((uint)iv[0] << 24) | ((uint)iv[1] << 16) | ((uint)iv[2] << 8) | iv[3]);
            uint p1 = o1 ^ w[1] ^ (((uint)iv[4] << 24) | ((uint)iv[5] << 16) | ((uint)iv[6] << 8) | iv[7]);
            uint v1 = (p0 >> 8) & 0xFF;
            uint v2 = p0 & 0xFF;
            return (p0 >> 16) == 0x1000 && v1 >= 1 && v1 <= 2 && v2 >= 1 && v2 <= 2 && p1 == 0x50402020;
        }
    }

    public sealed class Segment
    {
        public ulong Base;
        public byte[] Data;
    }

    public sealed class Snapshot
    {
        public Segment[] Segments;

        public int IndexOf(ulong addr)
        {
            int lo = 0;
            int hi = Segments.Length - 1;
            while (lo <= hi)
            {
                int mid = (lo + hi) >> 1;
                if (addr < Segments[mid].Base) hi = mid - 1;
                else if (addr >= Segments[mid].Base + (ulong)Segments[mid].Data.Length) lo = mid + 1;
                else return mid;
            }
            return -1;
        }

        public bool Read(ulong addr, byte[] dest, int length)
        {
            int i = IndexOf(addr);
            if (i < 0) return false;
            int offset = (int)(addr - Segments[i].Base);
            if (offset + length > Segments[i].Data.Length) return false;
            Buffer.BlockCopy(Segments[i].Data, offset, dest, 0, length);
            return true;
        }

        public ulong ReadPtr(ulong addr)
        {
            byte[] b = new byte[8];
            if (!Read(addr, b, 8)) return 0;
            return BitConverter.ToUInt64(b, 0);
        }

        public int ReadInt(ulong addr)
        {
            byte[] b = new byte[4];
            if (!Read(addr, b, 4)) return -1;
            return BitConverter.ToInt32(b, 0);
        }
    }

    public sealed class ContextGroup
    {
        public string Db;
        public byte[] Salt;
        public int Contexts;
        public List<byte[]> MaskedKeys = new List<byte[]>();
        public byte[] Iv;
        public byte[] Ct;
        public long FileSize;
    }

    public sealed class DatabaseKey
    {
        public string Path;
        public string Salt;
        public string Key;
    }

    public sealed class Outcome
    {
        public bool Ready;
        public string Stage;
        public int Contexts;
        public int Groups;
        public List<DatabaseKey> Databases = new List<DatabaseKey>();
    }

    public static class Engine
    {
        static readonly Aes256 Shared = new Aes256();

        [StructLayout(LayoutKind.Sequential)]
        struct MBI
        {
            public IntPtr BaseAddress;
            public IntPtr AllocationBase;
            public uint AllocationProtect;
            public IntPtr RegionSize;
            public uint State;
            public uint Protect;
            public uint Type;
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern int VirtualQueryEx(IntPtr h, IntPtr addr, out MBI mbi, int len);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool ReadProcessMemory(IntPtr h, IntPtr addr, [Out] byte[] buf, IntPtr size, out IntPtr read);
        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr h);

        static void ReadRegion(IntPtr h, ulong baseAddr, byte[] data)
        {
            int chunk = 1 << 16;
            byte[] buffer = new byte[chunk];
            for (int offset = 0; offset < data.Length; offset += chunk)
            {
                int count = Math.Min(chunk, data.Length - offset);
                IntPtr got;
                if (ReadProcessMemory(h, (IntPtr)(baseAddr + (ulong)offset), buffer, (IntPtr)count, out got) && (long)got == count)
                {
                    Buffer.BlockCopy(buffer, 0, data, offset, count);
                }
            }
        }

        public static Snapshot Capture(uint pid, uint maxSegmentBytes)
        {
            IntPtr h = OpenProcess(0x0410, false, pid);
            if (h == IntPtr.Zero) throw new InvalidOperationException("OpenProcess failed: " + Marshal.GetLastWin32Error());
            try
            {
                List<Segment> list = new List<Segment>();
                ulong addr = 0;
                int mbiSize = Marshal.SizeOf(typeof(MBI));
                while (addr < 0x7FFFFFFEFFFFUL)
                {
                    MBI mbi;
                    if (VirtualQueryEx(h, (IntPtr)addr, out mbi, mbiSize) == 0) break;
                    ulong regionBase = (ulong)mbi.BaseAddress.ToInt64();
                    ulong size = (ulong)mbi.RegionSize.ToInt64();
                    uint protect = mbi.Protect & 0xFF;
                    bool writable = protect == 0x04 || protect == 0x08 || protect == 0x40 || protect == 0x80;
                    if (mbi.State == 0x1000 && writable && (mbi.Protect & 0x100) == 0 && size > 0 && size <= maxSegmentBytes)
                    {
                        Segment segment = new Segment();
                        segment.Base = regionBase;
                        segment.Data = new byte[(int)size];
                        ReadRegion(h, regionBase, segment.Data);
                        list.Add(segment);
                    }
                    if (size == 0) break;
                    addr = regionBase + size;
                }
                Snapshot s = new Snapshot();
                s.Segments = list.ToArray();
                return s;
            }
            finally
            {
                CloseHandle(h);
            }
        }

        public static Outcome Run(uint pid, string dataRoot, uint maxSegmentBytes)
        {
            return Solve(Capture(pid, maxSegmentBytes), dataRoot);
        }

        public static Outcome Solve(Snapshot s, string dataRoot)
        {
            Outcome outcome = new Outcome();
            List<ContextGroup> groups = FindContexts(s, dataRoot);
            outcome.Groups = groups.Count;
            List<ContextGroup> references = new List<ContextGroup>();
            foreach (ContextGroup g in groups)
            {
                outcome.Contexts += g.Contexts;
                if (g.MaskedKeys.Count > 0 && g.Iv != null) references.Add(g);
            }
            outcome.Stage = "no-reference";
            if (references.Count == 0) return outcome;
            references.Sort(delegate(ContextGroup a, ContextGroup b) { return b.FileSize.CompareTo(a.FileSize); });
            outcome.Stage = "mask-missing";
            byte[] mask = null;
            for (int r = 0; r < references.Count && r < 2 && mask == null; r++)
            {
                mask = FindMask(s, references[r], 16);
                if (mask == null) mask = FindMask(s, references[r], 1);
            }
            if (mask == null) return outcome;
            foreach (ContextGroup g in groups)
            {
                if (g.Iv == null) continue;
                foreach (byte[] maskedKey in g.MaskedKeys)
                {
                    byte[] key = new byte[32];
                    for (int i = 0; i < 32; i++) key[i] = (byte)(maskedKey[i] ^ mask[i]);
                    if (!Shared.Open(key, g.Iv, g.Ct)) continue;
                    DatabaseKey item = new DatabaseKey();
                    item.Path = g.Db;
                    item.Salt = Hex(g.Salt);
                    item.Key = Hex(key);
                    outcome.Databases.Add(item);
                    break;
                }
            }
            outcome.Ready = outcome.Databases.Count > 0;
            outcome.Stage = outcome.Ready ? "ready" : "unverified";
            return outcome;
        }

        static List<ContextGroup> FindContexts(Snapshot s, string dataRoot)
        {
            Dictionary<string, ContextGroup> groups = new Dictionary<string, ContextGroup>();
            Dictionary<string, string> pageFiles = FindDatabaseFiles(dataRoot);
            byte[] salt = new byte[16];
            byte[] key = new byte[32];
            foreach (Segment segment in s.Segments)
            {
                byte[] d = segment.Data;
                for (int o = 4; o + 8 <= d.Length; o += 4)
                {
                    if (d[o] != 0x00 || d[o + 1] != 0xE8 || d[o + 2] != 0x03 || d[o + 3] != 0x00 || d[o + 4] != 0x02 || d[o + 5] != 0x00 || d[o + 6] != 0x00 || d[o + 7] != 0x00) continue;
                    ulong codec = segment.Base + (ulong)o - 4;
                    if (s.ReadInt(codec + 0x10) != 32 || s.ReadInt(codec + 0x1C) != 4096 || s.ReadInt(codec + 0x24) != 80) continue;
                    if (!s.Read(s.ReadPtr(codec + 0x48), salt, 16)) continue;
                    string saltHex = Hex(salt);
                    ContextGroup group;
                    if (!groups.TryGetValue(saltHex, out group))
                    {
                        group = new ContextGroup();
                        group.Salt = (byte[])salt.Clone();
                        string pageFile;
                        if (pageFiles.TryGetValue(saltHex, out pageFile))
                        {
                            group.Db = pageFile.Substring(dataRoot.Length).TrimStart('\\');
                            group.FileSize = new FileInfo(pageFile).Length;
                            LoadPage(group, pageFile);
                        }
                        groups[saltHex] = group;
                    }
                    group.Contexts++;
                    for (int c = 0; c < 2; c++)
                    {
                        ulong ctx = s.ReadPtr(codec + (c == 0 ? 0x68UL : 0x70UL));
                        if (ctx == 0 || !s.Read(s.ReadPtr(ctx + 8), key, 32)) continue;
                        if (group.MaskedKeys.Count < 4 && !ContainsKey(group.MaskedKeys, key)) group.MaskedKeys.Add((byte[])key.Clone());
                    }
                }
            }
            List<ContextGroup> result = new List<ContextGroup>();
            foreach (ContextGroup g in groups.Values) result.Add(g);
            return result;
        }

        static bool ContainsKey(List<byte[]> keys, byte[] key)
        {
            foreach (byte[] k in keys)
            {
                bool same = true;
                for (int i = 0; i < 32; i++)
                {
                    if (k[i] != key[i]) { same = false; break; }
                }
                if (same) return true;
            }
            return false;
        }

        static Dictionary<string, string> FindDatabaseFiles(string dataRoot)
        {
            Dictionary<string, string> map = new Dictionary<string, string>();
            if (!Directory.Exists(dataRoot)) return map;
            foreach (string account in Directory.GetDirectories(dataRoot))
            {
                string storage = Path.Combine(account, "db_storage");
                if (!Directory.Exists(storage)) continue;
                foreach (string file in Directory.GetFiles(storage, "*.db", SearchOption.AllDirectories))
                {
                    try
                    {
                        byte[] page = ReadPage(file);
                        if (page != null && !map.ContainsKey(Hex(page, 0, 16))) map.Add(Hex(page, 0, 16), file);
                    }
                    catch { }
                }
            }
            return map;
        }

        static byte[] ReadPage(string file)
        {
            using (FileStream fs = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                if (fs.Length < 4096) return null;
                byte[] page = new byte[4096];
                int read = 0;
                while (read < 4096)
                {
                    int count = fs.Read(page, read, 4096 - read);
                    if (count <= 0) break;
                    read += count;
                }
                return read == 4096 ? page : null;
            }
        }

        static void LoadPage(ContextGroup group, string file)
        {
            byte[] page = ReadPage(file);
            if (page == null) return;
            for (int i = 0; i < 16; i++)
            {
                if (page[i] != group.Salt[i]) return;
            }
            group.Iv = new byte[16];
            group.Ct = new byte[16];
            Buffer.BlockCopy(page, 4016, group.Iv, 0, 16);
            Buffer.BlockCopy(page, 16, group.Ct, 0, 16);
        }

        static byte[] FindMask(Snapshot s, ContextGroup reference, int step)
        {
            List<int[]> items = new List<int[]>();
            const int chunk = 1 << 22;
            for (int i = 0; i < s.Segments.Length; i++)
            {
                int length = s.Segments[i].Data.Length;
                for (int start = 0; start + 32 <= length; start += chunk) items.Add(new int[] { i, start, Math.Min(length, start + chunk + 31) });
            }
            byte[] found = null;
            ThreadLocal<Aes256> tls = new ThreadLocal<Aes256>(delegate { return new Aes256(); });
            Parallel.For(0, items.Count, delegate(int index, ParallelLoopState loopState)
            {
                if (found != null) return;
                int[] item = items[index];
                byte[] d = s.Segments[item[0]].Data;
                byte[] key = new byte[32];
                byte[] maskedKey = reference.MaskedKeys[0];
                Aes256 aes = tls.Value;
                int[] stamp = new int[256];
                int mark = 0;
                for (int o = item[1]; o + 32 <= item[2]; o += step)
                {
                    if ((o & 0xFFFFF) == 0 && found != null) break;
                    mark++;
                    int distinct = 0;
                    for (int i = 0; i < 32; i++)
                    {
                        int v = d[o + i];
                        if (stamp[v] != mark)
                        {
                            stamp[v] = mark;
                            distinct++;
                        }
                    }
                    if (distinct < 20) continue;
                    for (int i = 0; i < 32; i++) key[i] = (byte)(maskedKey[i] ^ d[o + i]);
                    if (!aes.Open(key, reference.Iv, reference.Ct)) continue;
                    byte[] mask = new byte[32];
                    Buffer.BlockCopy(d, o, mask, 0, 32);
                    Interlocked.CompareExchange(ref found, mask, null);
                    loopState.Stop();
                    break;
                }
            });
            tls.Dispose();
            return found;
        }

        static string Hex(byte[] data)
        {
            return Hex(data, 0, data.Length);
        }

        static string Hex(byte[] data, int offset, int length)
        {
            char[] c = new char[length * 2];
            for (int i = 0; i < length; i++)
            {
                int v = data[offset + i];
                c[2 * i] = "0123456789abcdef"[v >> 4];
                c[2 * i + 1] = "0123456789abcdef"[v & 15];
            }
            return new string(c);
        }
    }
}
'@

function Get-WeixinDecodeDataRoot {
    $candidates = @()
    $configDir = Join-Path $env:APPDATA 'Tencent\xwechat\config'
    if (Test-Path -LiteralPath $configDir) {
        foreach ($ini in @(Get-ChildItem -LiteralPath $configDir -Filter '*.ini' -File -ErrorAction SilentlyContinue)) {
            $candidates += ([IO.File]::ReadAllText($ini.FullName).Trim() + '\xwechat_files')
        }
    }
    $candidates += (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'xwechat_files')
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Container) { return $candidate }
    }
    return $null
}

function Get-WeixinDecodeTarget {
    $sessionId = (Get-Process -Id $PID).SessionId
    $sorted = @(Get-Process -Name Weixin -ErrorAction SilentlyContinue | Where-Object { $_.SessionId -eq $sessionId } | Sort-Object WorkingSet64 -Descending)
    foreach ($process in $sorted) {
        try {
            foreach ($module in $process.Modules) {
                if ($module.ModuleName -ieq 'Weixin.dll') { return [uint32]$process.Id }
            }
        } catch {}
    }
    return $null
}

function Get-WeixinDecodeOutcome([uint32]$ProcessId, [string]$DataRoot) {
    try {
        return [WeixinDecodePrep.Engine]::Run($ProcessId, $DataRoot, [uint32]268435456)
    } catch {
        return $null
    }
}

Invoke-DriverMain -MutexName 'Local\AidWorkAgent.WeixinCli.DecodePrep' -Body {
    $targetId = Get-WeixinDecodeTarget
    if ($null -eq $targetId) { Throw-DriverError 'WEIXIN_NOT_FOUND' '不能解码' }
    $dataRoot = Get-WeixinDecodeDataRoot
    if (-not $dataRoot) { Throw-DriverError 'CONTENT_UNAVAILABLE' '不能解码' }
    $outcome = Get-WeixinDecodeOutcome $targetId $dataRoot
    if ($null -eq $outcome -or -not $outcome.Ready) { Throw-DriverError 'CONTENT_UNAVAILABLE' '不能解码' }
    $databases = @(foreach ($db in $outcome.Databases) { @{ path = $db.Path; salt = $db.Salt; key = $db.Key } })
    $payload = @{ version = 1; databases = $databases } | ConvertTo-Json -Compress -Depth 5
    $blob = [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect(
        [Text.Encoding]::UTF8.GetBytes($payload), $null, [Security.Cryptography.DataProtectionScope]::CurrentUser))
    @{ ready = $true; encrypted_key = $blob; database_count = $databases.Count; data_root = $dataRoot }
}
