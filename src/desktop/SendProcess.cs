using System;
using System.IO;
using System.IO.Pipes;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using Microsoft.Win32.SafeHandles;

// Windows x64. Only a bootstrap pipe read end is inherited. All capabilities
// are duplicated directly into this particular child with reduced access.
internal static class SendProcess
{
    internal const uint Synchronize = 0x100000, MapRead = 4, MapWrite = 2;
    internal const int Timeout = 258;
    static readonly IntPtr Self = new IntPtr(-1);

    [StructLayout(LayoutKind.Sequential)]
    struct Startup
    {
        internal int Size;
        internal IntPtr Reserved, Desktop, Title;
        internal int X, Y, W, H, Columns, Rows, Fill, Flags;
        internal short Show, Padding;
        internal IntPtr Reserved2, Input, Output, Error, Attributes;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ProcessHandles
    {
        internal IntPtr Process, Thread;
        internal int Pid, Tid;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct JobLimits
    {
        internal long ProcessTime, JobTime;
        internal int Flags;
        internal UIntPtr MinWork, MaxWork;
        internal int ActiveCount;
        internal UIntPtr Affinity;
        internal int Priority, Scheduling;
        internal long Reads, Writes, Other, ReadBytes, WrittenBytes, OtherBytes;
        internal UIntPtr ProcessMemory, JobMemory, PeakProcess, PeakJob;
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern SafeFileHandle CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32.dll")]
    static extern bool SetInformationJobObject(SafeFileHandle job, int kind, ref JobLimits limits, int size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool UpdateProcThreadAttribute(IntPtr list, int flags, IntPtr key, ref IntPtr value,
                                                 IntPtr size, IntPtr previous, IntPtr length);
    [DllImport("kernel32.dll")]
    static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateProcess(string executable, StringBuilder command, IntPtr security, IntPtr thread,
        bool inherit, int flags, IntPtr environment, string directory, ref Startup startup, out ProcessHandles handles);
    [DllImport("kernel32.dll")]
    static extern bool DuplicateHandle(IntPtr source, IntPtr handle, IntPtr target, out IntPtr duplicate,
                                       uint rights, bool inherit, uint flags);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetStdHandle(int number);
    [DllImport("kernel32.dll")]
    static extern bool PeekNamedPipe(SafeFileHandle pipe, IntPtr bytes, int count, IntPtr read,
                                     out int available, IntPtr remaining);
    [DllImport("kernel32.dll")]
    internal static extern int WaitForSingleObject(SafeFileHandle wait, int milliseconds);
    [DllImport("kernel32.dll")]
    internal static extern bool ReleaseMutex(SafeFileHandle mutex);
    [DllImport("kernel32.dll")]
    internal static extern bool GetExitCodeProcess(SafeFileHandle process, out int code);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    internal static extern SafeFileHandle CreateEvent(IntPtr security, bool manual, bool initial, string name);
    [DllImport("kernel32.dll")]
    internal static extern bool SetEvent(SafeFileHandle handle);

    static IntPtr Copy(IntPtr handle, IntPtr process, uint rights)
    {
        IntPtr result;
        if (!DuplicateHandle(Self, handle, process, out result, rights, false, 0)) throw new IOException();
        return result;
    }

    internal static SafeFileHandle CopyHere(SafeHandle handle, uint rights)
    {
        var result = new SafeFileHandle(Copy(handle.DangerousGetHandle(), Self, rights), true);
        GC.KeepAlive(handle);
        return result;
    }

    internal static long Give(SafeFileHandle child, SafeHandle handle, uint rights)
    {
        IntPtr original = handle == null ? Self : handle.DangerousGetHandle();
        IntPtr result = Copy(original, child.DangerousGetHandle(), rights);
        GC.KeepAlive(handle);
        GC.KeepAlive(child);
        return result.ToInt64();
    }

    internal static SafeFileHandle Receive()
    {
        using (var bootstrap = new SafeFileHandle(GetStdHandle(-10), false))
        using (var stream = new FileStream(bootstrap, FileAccess.Read, 8))
        using (var input = new BinaryReader(stream))
        {
            var timer = Stopwatch.StartNew();
            for (;;)
            {
                int bytes;
                if (!PeekNamedPipe(bootstrap, IntPtr.Zero, 0, IntPtr.Zero, out bytes, IntPtr.Zero) ||
                    timer.ElapsedMilliseconds > 5000) throw new IOException();
                if (bytes >= 8) break;
                Thread.Sleep(10);
            }
            long handle = input.ReadInt64();
            if (handle <= 0) throw new InvalidDataException();
            return new SafeFileHandle(new IntPtr(handle), true);
        }
    }

    static SafeFileHandle CreateWorkerJob()
    {
        const int ActiveProcessLimit = 8, KillOnJobClose = 0x2000, ExtendedLimitInformation = 9;
        var limits = new JobLimits { Flags = ActiveProcessLimit | KillOnJobClose, ActiveCount = 1 };
        var job = CreateJobObject(IntPtr.Zero, null);
        if (job.IsInvalid || !SetInformationJobObject(job, ExtendedLimitInformation, ref limits,
                                                       Marshal.SizeOf(limits)))
        {
            job.Dispose();
            throw new IOException();
        }
        return job;
    }

    static SafeFileHandle Spawn(string exe, string folder, AnonymousPipeServerStream output, SafeFileHandle job)
    {
        const int HandleList = 0x20002, JobList = 0x2000D, NoWindow = 0x08000000;
        const int UnicodeEnvironment = 0x400, ExtendedStartupInfo = 0x80000;
        IntPtr zero = IntPtr.Zero, size = zero, list = zero, env = zero;
        bool initialized = false;
        try
        {
            InitializeProcThreadAttributeList(zero, 2, 0, ref size);
            if (size == zero) throw new IOException();
            list = Marshal.AllocHGlobal(size);
            if (!InitializeProcThreadAttributeList(list, 2, 0, ref size)) throw new IOException();
            initialized = true;
            IntPtr read = output.ClientSafePipeHandle.DangerousGetHandle();
            var start = new Startup {
                Size = Marshal.SizeOf(typeof(Startup)), Flags = 0x100, Input = read, Attributes = list
            };
            if (!UpdateProcThreadAttribute(list, 0, (IntPtr)HandleList, ref read,
                                           (IntPtr)IntPtr.Size, zero, zero)) throw new IOException();
            // Associate at creation, not afterwards. Only the pipe is in the
            // inherit list. No child can extend this anonymous job's lifetime.
            IntPtr ownedJob = job.DangerousGetHandle();
            if (!UpdateProcThreadAttribute(list, 0, (IntPtr)JobList, ref ownedJob,
                                           (IntPtr)IntPtr.Size, zero, zero)) throw new IOException();
            string system = Environment.SystemDirectory;
            string windows = Path.GetDirectoryName(system);
            env = Marshal.StringToHGlobalUni("PATH=" + system + "\0SystemRoot=" + windows +
                                            "\0WINDIR=" + windows + "\0\0");
            ProcessHandles handles;
            if (!CreateProcess(exe, new StringBuilder("\"" + exe + "\""), zero, zero, true,
                NoWindow | UnicodeEnvironment | ExtendedStartupInfo, env, folder, ref start, out handles))
                throw new IOException();
            new SafeFileHandle(handles.Thread, true).Dispose();
            return new SafeFileHandle(handles.Process, true);
        }
        finally
        {
            if (initialized) DeleteProcThreadAttributeList(list);
            Marshal.FreeHGlobal(list);
            Marshal.FreeHGlobal(env);
            GC.KeepAlive(output);
            GC.KeepAlive(job);
        }
    }

    // Observe the exact process object, not a PID. This independent monitor
    // also covers a worker that hangs before reading its bootstrap handle.
    static void MonitorWorker(SafeFileHandle child, SafeFileHandle job, Func<bool> live)
    {
        var owned = CopyHere(child, Synchronize);
        try
        {
            var monitor = new Thread(delegate()
            {
                using (job)
                using (owned)
                {
                    try
                    {
                        while (WaitForSingleObject(owned, 12) == Timeout && live()) { }
                    }
                    catch (Exception) { /* On lost control stop this worker only. */ }
                    // Closing this one-worker job is the fallback when even
                    // cooperative cancellation and the worker watchdog stall.
                    WaitForSingleObject(owned, 600);
                }
            }) { IsBackground = true };
            monitor.Start();
        }
        catch
        {
            owned.Dispose();
            throw;
        }
    }

    static void LocalDirectory(string directory)
    {
        if (String.IsNullOrEmpty(directory) || !Regex.IsMatch(directory, @"\A[A-Za-z]:\\[^:]") ||
            Path.GetFullPath(directory) != directory)
            throw new InvalidDataException();
        string current = directory.Substring(0, 3);
        var drive = new DriveInfo(current);
        if (drive.DriveType != DriveType.Fixed || drive.DriveFormat != "NTFS")
            throw new InvalidDataException();
        foreach (string component in directory.Substring(3).Split('\\'))
        {
            if (component.Length == 0 || component.EndsWith(" ") || component.EndsWith("."))
                throw new InvalidDataException();
            current = Path.Combine(current, component);
            var attributes = File.GetAttributes(current);
            if ((attributes & (FileAttributes.Directory | FileAttributes.ReparsePoint)) !=
                FileAttributes.Directory) throw new InvalidDataException();
        }
    }

    // The trusted host supplies the approved sibling name and pinned digest.
    // There is no page command, search path, shell or arbitrary argument list.
    internal static SafeFileHandle Launch(string sibling, string folder, byte[] expected,
                                          Func<bool> live, Func<SafeFileHandle, long> handoff)
    {
        if (sibling == null || !Regex.IsMatch(sibling, @"\A[A-Za-z0-9_-]{1,64}\.exe\z") ||
            expected == null || expected.Length != 32)
            throw new InvalidDataException();
        string exe = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, sibling);
        LocalDirectory(Path.GetDirectoryName(exe));
        LocalDirectory(folder);
        if ((File.GetAttributes(exe) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException();
        using (var file = new FileStream(exe, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (var hash = SHA256.Create())
        {
            if (!hash.ComputeHash(file).SequenceEqual(expected)) throw new InvalidDataException();
            using (var pipe = new AnonymousPipeServerStream(PipeDirection.Out, HandleInheritability.Inheritable))
            {
                var job = CreateWorkerJob();
                bool monitored = false;
                try
                {
                    using (var process = Spawn(exe, folder, pipe, job))
                    {
                        MonitorWorker(process, job, live);
                        monitored = true;
                        pipe.DisposeLocalCopyOfClientHandle();
                        byte[] address = BitConverter.GetBytes(handoff(process));
                        pipe.Write(address, 0, address.Length);
                        // Retain only synchronization and exit-status rights.
                        return CopyHere(process, Synchronize | 0x1000);
                    }
                }
                finally { if (!monitored) job.Dispose(); }
            }
        }
    }
}

internal sealed class SendView : SafeHandleZeroOrMinusOneIsInvalid
{
    [DllImport("kernel32.dll")]
    static extern SendView MapViewOfFile(SafeHandle section, uint access, uint high, uint low, UIntPtr bytes);
    [DllImport("kernel32.dll")]
    static extern bool UnmapViewOfFile(IntPtr view);

    SendView() : base(true) { }
    protected override bool ReleaseHandle() { return UnmapViewOfFile(handle); }

    internal static SendView Map(SafeHandle section, int size, bool write)
    {
        var view = MapViewOfFile(section, SendProcess.MapRead | (write ? SendProcess.MapWrite : 0),
                                 0, 0, (UIntPtr)size);
        if (view.IsInvalid) { view.Dispose(); throw new IOException(); }
        return view;
    }

    internal int Read(int offset) { return Marshal.ReadInt32(handle, offset); }
    internal long Number(int offset) { return Marshal.ReadInt64(handle, offset); }
    internal void Write(int offset, int value) { Marshal.WriteInt32(handle, offset, value); }
    internal byte[] Bytes(int offset, int count)
    {
        var data = new byte[count];
        Marshal.Copy(IntPtr.Add(handle, offset), data, 0, count);
        return data;
    }
}
