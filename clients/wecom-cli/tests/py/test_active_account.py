"""当前主窗口进程归属：真实 Windows 句柄接口 + 合成文件，不访问用户数据。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'drivers' / 'py'))
import wecom_localdb as drv


class ActiveAccountTests(unittest.TestCase):
    def test_only_unique_local_message_db_is_evidence(self):
        one = r'C:\data\111\Data\message.db'
        self.assertEqual(drv._account_from_message_paths(42, [one, one.upper()])['message_db'].lower(), one.lower())
        self.assertEqual(drv._account_from_message_paths(42, [one, r'C:\data\222\Data\message.db'])['error'], 'ACCOUNT_AMBIGUOUS')
        self.assertEqual(drv._account_from_message_paths(42, [r'\\server\111\Data\message.db', r'C:\data\111\Data\user.db'])['error'], 'ACCOUNT_UNAVAILABLE')
        self.assertFalse(drv._account_from_message_paths(42, [one, r'\\server\222\Data\message.db'])['ok'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows 句柄 API')
    def test_same_pid_live_handles_follow_account_change_and_reject_ambiguity(self):
        """名字相同的合成进程只开空文件；同 PID 释放/切换后不得沿用旧证据。"""
        import ctypes as c

        with tempfile.TemporaryDirectory(prefix='wecom-account-test-') as temp:
            base = Path(temp)
            source = base / 'hold.cs'
            helper = base / 'WXWork.exe'
            source.write_text('''using System; using System.IO; using System.Collections.Generic;
using System.Runtime.InteropServices; using Microsoft.Win32.SafeHandles;
class Hold {
  [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern SafeFileHandle CreateFile(string path, uint access, uint share, IntPtr security,
    uint creation, uint flags, IntPtr template);
  static void Main() {
  var handles = new List<FileStream>();
  SafeFileHandle volume = null;
  try { string line; while ((line = Console.ReadLine()) != null) {
    if (line == "EXIT") return;
    if (line == "OPEN_VOLUME") {
      volume = CreateFile(@"\\\\.\\" + Environment.GetEnvironmentVariable("SystemDrive"),
        0, 7, IntPtr.Zero, 3, 0, IntPtr.Zero);
      Console.WriteLine(volume.IsInvalid ? "ERROR " + Marshal.GetLastWin32Error() : "READY"); continue;
    }
    if (line == "CLOSE_VOLUME") {
      volume.Dispose(); volume = null; Console.WriteLine("READY"); continue;
    }
    if (line == "FIRST_HANDLE") {
      Console.WriteLine(handles[0].SafeFileHandle.DangerousGetHandle().ToInt64()); continue;
    }
    if (line == "CLOSE_FIRST") {
      handles[0].Dispose(); handles.RemoveAt(0); Console.WriteLine("READY"); continue;
    }
    foreach (var h in handles) h.Dispose(); handles.Clear();
    if (line.Length > 0) foreach (var p in line.Split('|'))
      handles.Add(File.Open(p, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete));
    Console.WriteLine("READY");
  } } finally { foreach (var h in handles) h.Dispose(); if (volume != null) volume.Dispose(); }
} }''', encoding='utf-8')
            quote = lambda p: "'" + str(p).replace("'", "''") + "'"
            subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
                            'Add-Type -Path ' + quote(source) + ' -OutputAssembly ' + quote(helper)
                            + ' -OutputType ConsoleApplication'], check=True, capture_output=True, timeout=30)
            paths = []
            for account in ['111', '222', '333']:
                path = base / account / 'Data' / 'message.db'
                path.parent.mkdir(parents=True)
                path.touch()
                paths.append(str(path))
            with subprocess.Popen([str(helper)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as child:
                def command(line):
                    child.stdin.write(line + '\n')
                    child.stdin.flush()
                    return child.stdout.readline().strip()

                def set_opened(opened):
                    self.assertEqual(command('|'.join(opened)), 'READY')

                def wrap_library(library, name, wrap, **options):
                    load = c.WinDLL
                    dll = load(library, **options)
                    native = getattr(dll, name)

                    def intercepted(*args):
                        native.argtypes = intercepted.argtypes
                        return wrap(native, *args)

                    setattr(dll, name, intercepted)
                    return patch.object(c, 'WinDLL', side_effect=lambda name, *args, **kwargs:
                                        dll if name == library else load(name, *args, **kwargs))

                def wrap_kernel(name, wrap):
                    return wrap_library('kernel32', name, wrap, use_last_error=True)

                try:
                    for opened, expected in [([paths[0]], paths[0]), (paths[:2], 'ACCOUNT_AMBIGUOUS'),
                                             ([paths[1]], paths[1]), ([], 'ACCOUNT_UNAVAILABLE')]:
                        set_opened(opened)
                        payload = drv.cmd_active_account(child.pid)
                        if expected.endswith('message.db'):
                            self.assertTrue(payload['ok'], payload)
                            self.assertEqual(os.path.normcase(payload['message_db']), os.path.normcase(expected))
                        else:
                            self.assertEqual(payload['error'], expected)
                    with self.subTest('a live raw volume is not another message database'):
                        set_opened([paths[0]])
                        self.assertEqual(command('OPEN_VOLUME'), 'READY')
                        try:
                            self.assertEqual(drv.cmd_active_account(child.pid),
                                             {'ok': True, 'pid': child.pid, 'message_db': paths[0]})
                        finally:
                            self.assertEqual(command('CLOSE_VOLUME'), 'READY')

                    for hidden_database in [False, True]:
                        with self.subTest('only a confirmed non-database NT path may be ignored', hidden_database=hidden_database):
                            unrelated = base / 'nt-only-cache.tmp'
                            unrelated.touch()
                            nt_only = paths[1] if hidden_database else str(unrelated)
                            set_opened([paths[0], nt_only])
                            fallback = []

                            def no_dos_name(native, handle, path, size, flags):
                                count = native(handle, path, size, flags)
                                if count and (path.value.endswith(nt_only[2:])):
                                    fallback.append(flags)
                                    if flags == 0:
                                        c.set_last_error(3)
                                        return 0
                                return count

                            with wrap_kernel('GetFinalPathNameByHandleW', no_dos_name):
                                payload = drv.cmd_active_account(child.pid)
                            self.assertEqual(fallback, [0, 2])
                            self.assertEqual(payload, {'ok': False, 'error': 'HANDLE_QUERY_FAILED'} if hidden_database
                                             else {'ok': True, 'pid': child.pid, 'message_db': paths[0]})
                    with self.subTest('an unrelated disk handle really closes after enumeration'):
                        unrelated = base / 'cache.tmp'
                        unrelated.touch()
                        set_opened([str(unrelated), paths[1]])
                        stale_handle = int(command('FIRST_HANDLE'))
                        observed_errors = []

                        def duplicate(native, *args):
                            if args[1] == stale_handle and not observed_errors:
                                self.assertEqual(command('CLOSE_FIRST'), 'READY')
                                result = native(*args)
                                observed_errors.append(c.get_last_error())
                                self.assertFalse(result)
                                return result
                            return native(*args)

                        with wrap_kernel('DuplicateHandle', duplicate):
                            payload = drv.cmd_active_account(child.pid)
                        self.assertEqual(observed_errors, [6])
                        self.assertEqual(payload, {'ok': True, 'pid': child.pid, 'message_db': paths[1]})

                    with self.subTest('a retry discards paths preceding the failure when the same PID switches account'):
                        set_opened(paths[:2])
                        attempts = []

                        def switch_during_path_query(native, handle, path, size, flags):
                            count = native(handle, path, size, flags)
                            if count and path.value.lower().endswith(r'\data\message.db'):
                                attempts.append(path.value)
                                if len(attempts) == 2:
                                    set_opened([paths[2]])
                                    c.set_last_error(6)
                                    return 0
                            return count

                        with wrap_kernel('GetFinalPathNameByHandleW', switch_during_path_query):
                            payload = drv.cmd_active_account(child.pid)
                        self.assertEqual(len(attempts), 3)
                        self.assertEqual(payload, {'ok': True, 'pid': child.pid, 'message_db': paths[2]})

                    for error, expected_calls in [(6, 4), (5, 1)]:
                        with self.subTest('persistent file type errors fail after only the allowed attempts', error=error):
                            set_opened([paths[0]])
                            attempts = []

                            def fail_file_type(_native, handle):
                                attempts.append(handle)
                                c.set_last_error(error)
                                return 0

                            with wrap_kernel('GetFileType', fail_file_type):
                                payload = drv.cmd_active_account(child.pid)
                            self.assertEqual(len(attempts), expected_calls)
                            self.assertEqual(payload, {'ok': False, 'error': 'HANDLE_QUERY_FAILED'})

                    # CLI 协议也必须拒绝非 WXWork 映像，不能只靠调用方传 PID。
                    proc = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'drivers' / 'py' / 'wecom_localdb.py'),
                                           'active-account', str(os.getpid())], capture_output=True, text=True, timeout=10)
                    payload = json.loads(proc.stdout.split('LOCALDB_JSON:')[-1])
                    self.assertEqual(payload['error'], 'PROCESS_MISMATCH')
                    with self.subTest('target process exits just before its snapshot'):
                        snapshots = []

                        def exit_when_sampling(native, *args):
                            snapshots.append(args[0])
                            if len(snapshots) == 2:
                                self.assertEqual(command('EXIT'), '')
                                child.wait(timeout=10)
                            return native(*args)

                        with wrap_library('ntdll', 'NtQueryInformationProcess', exit_when_sampling):
                            self.assertEqual(drv.cmd_active_account(child.pid),
                                             {'ok': False, 'error': 'PROCESS_EXITED'})
                        self.assertEqual(len(snapshots), 2)
                finally:
                    child.stdin.close()
                    child.wait(timeout=10)


if __name__ == '__main__':
    unittest.main()
