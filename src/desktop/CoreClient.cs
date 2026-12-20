using System;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

// One pipe owner per StudioWindow. All I/O runs outside the WinForms UI
// thread. Closing the window always releases the kill-on-close job.
internal sealed partial class CoreClient : IDisposable
{
    readonly AnonymousPipeServerStream input;
    readonly AnonymousPipeServerStream output;
    readonly AnonymousPipeServerStream errors;
    SafeFileHandle job;
    SafeFileHandle process;
    int closed, busy;

    internal CoreClient(string work)
    {
        try
        {
            string exe = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "core", "RallyCore.exe");
            if (!File.Exists(exe)) throw new FileNotFoundException();
            input = new AnonymousPipeServerStream(PipeDirection.Out, HandleInheritability.Inheritable);
            output = new AnonymousPipeServerStream(PipeDirection.In, HandleInheritability.Inheritable);
            errors = new AnonymousPipeServerStream(PipeDirection.In, HandleInheritability.Inheritable);
            job = CoreJob.Create();
            process = CoreJob.Launch(job, exe, work, input, output, errors);
            input.DisposeLocalCopyOfClientHandle();
            output.DisposeLocalCopyOfClientHandle();
            errors.DisposeLocalCopyOfClientHandle();
            var drain = new Thread(DrainErrors) { IsBackground = true };
            drain.Start();
        }
        catch { Dispose(); throw; }
    }

    void DrainErrors()
    {
        // Never forward exception output, archive names or paths.
        try { errors.CopyTo(Stream.Null, 4096); }
        catch (IOException) { }
        catch (ObjectDisposedException) { }
    }

    internal bool IsRunning
    {
        get { return closed == 0 && CoreJob.Running(process, 0); }
    }

    internal StatusReply Query()
    {
        string id = Guid.NewGuid().ToString("N");
        return Exchange(DesktopProtocol.Request(id), stream => DesktopProtocol.Read(stream, id));
    }

    internal LibraryReply Library(string op, string id, StatusReply state, string body)
    {
        var request = DesktopProtocol.LibraryRequest(op, id, state, body);
        return Exchange(request, stream => DesktopProtocol.ReadLibrary(stream, id, op));
    }

    internal HistoryPage History(StatusReply status, string fingerprint, HistoryClip clip, int offset)
    {
        string id = Guid.NewGuid().ToString("N");
        var request = DesktopProtocol.HistoryRequest(id, status, fingerprint, clip, offset);
        return Exchange(request, stream => DesktopProtocol.ReadHistory(stream, id, status, fingerprint, clip, offset));
    }

    T Exchange<T>(byte[] request, Func<Stream,T> read)
    {
        if (Interlocked.Exchange(ref busy, 1) != 0) throw new InvalidOperationException();
        try { return ExchangeOwned(request, read); }
        finally { Interlocked.Exchange(ref busy, 0); }
    }

    T ExchangeOwned<T>(byte[] request, Func<Stream,T> read)
    {
        if (!IsRunning) throw new IOException();
        input.Write(request, 0, request.Length);
        input.Flush();
        var result = read(output);
        if (!IsRunning) throw new IOException();
        return result;
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref closed, 1) != 0) return;
        try
        {
            if (input != null) input.Dispose();
            // Give the core a bounded interval to observe EOF and close its archive.
            if (process != null && !process.IsInvalid) CoreJob.Running(process, 600);
        }
        finally
        {
            if (job != null) job.Dispose();
            if (process != null) process.Dispose();
            if (output != null) output.Dispose();
            if (errors != null) errors.Dispose();
        }
    }
}

// Windows 11 x64. Attach the job and exact inherited handles at process creation.
// A subsequent AssignProcessToJobObject would leave an unowned startup interval.
internal static class CoreJob
{
    const int KillOnClose = 0x2000;
    const int ExtendedLimitInfo = 9;
    const int ExtendedStartupInfo = 0x80000;
    const int UnicodeEnvironment = 0x400;
    const int NoWindow = 0x08000000;
    const int UseStdHandles = 0x100;
    const int HandleList = 0x20002;
    const int JobList = 0x2000D;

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

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(SafeFileHandle job, int kind, ref JobLimits data, int size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool UpdateProcThreadAttribute(IntPtr list, int flags, IntPtr key, IntPtr value,
                                                 IntPtr size, IntPtr previous, IntPtr length);
    [DllImport("kernel32.dll")]
    static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateProcess(string executable, StringBuilder command, IntPtr security, IntPtr thread,
        bool inherit, int flags, IntPtr environment, string directory, ref Startup startup, out ProcessHandles handles);
    [DllImport("kernel32.dll")]
    static extern int WaitForSingleObject(SafeFileHandle process, int milliseconds);

    static void Ensure(bool success)
    {
        if (!success) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
    }

    internal static bool Running(SafeFileHandle process, int timeout)
    {
        return WaitForSingleObject(process, timeout) == 258; // WAIT_TIMEOUT
    }

    internal static SafeFileHandle Create()
    {
        var job = CreateJobObject(IntPtr.Zero, null);
        Ensure(!job.IsInvalid);
        var limits = new JobLimits { Flags = KillOnClose };
        try
        {
            Ensure(SetInformationJobObject(job, ExtendedLimitInfo, ref limits, Marshal.SizeOf(limits)));
            return job;
        }
        catch { job.Dispose(); throw; }
    }

    static string EnvironmentBlock(string work)
    {
        string system = Environment.SystemDirectory;
        string windows = Path.GetDirectoryName(system);
        return "PATH=" + system + "\0SystemRoot=" + windows + "\0TEMP=" + work + "\0TMP=" + work +
               "\0WINDIR=" + windows + "\0\0";
    }

    internal static SafeFileHandle Launch(SafeFileHandle job, string exe, string work,
        AnonymousPipeServerStream input, AnonymousPipeServerStream output, AnonymousPipeServerStream errors)
    {
        IntPtr zero = IntPtr.Zero, size = zero, list = zero, values = zero, env = zero;
        bool initialized = false;
        try
        {
            InitializeProcThreadAttributeList(zero, 2, 0, ref size);
            Ensure(size != zero);
            list = Marshal.AllocHGlobal(size);
            Ensure(InitializeProcThreadAttributeList(list, 2, 0, ref size));
            initialized = true;
            var start = new Startup {
                Size = Marshal.SizeOf(typeof(Startup)), Flags = UseStdHandles,
                Input = input.ClientSafePipeHandle.DangerousGetHandle(),
                Output = output.ClientSafePipeHandle.DangerousGetHandle(),
                Error = errors.ClientSafePipeHandle.DangerousGetHandle(),
                Attributes = list
            };
            var inherited = new[] { start.Input, start.Output, start.Error, job.DangerousGetHandle() };
            values = Marshal.AllocHGlobal(inherited.Length * IntPtr.Size);
            Marshal.Copy(inherited, 0, values, inherited.Length);
            Ensure(UpdateProcThreadAttribute(list, 0, (IntPtr)HandleList, values, (IntPtr)(3 * IntPtr.Size), zero, zero));
            Ensure(UpdateProcThreadAttribute(list, 0, (IntPtr)JobList, IntPtr.Add(values, 3 * IntPtr.Size),
                                             (IntPtr)IntPtr.Size, zero, zero));
            env = Marshal.StringToHGlobalUni(EnvironmentBlock(work));
            ProcessHandles handles;
            Ensure(CreateProcess(exe, new StringBuilder("\"" + exe + "\""), zero, zero, true,
                NoWindow | UnicodeEnvironment | ExtendedStartupInfo, env, work, ref start, out handles));
            new SafeFileHandle(handles.Thread, true).Dispose();
            return new SafeFileHandle(handles.Process, true);
        }
        finally
        {
            if (initialized) DeleteProcThreadAttributeList(list);
            Marshal.FreeHGlobal(list);
            Marshal.FreeHGlobal(values);
            Marshal.FreeHGlobal(env);
            GC.KeepAlive(input); GC.KeepAlive(output); GC.KeepAlive(errors); GC.KeepAlive(job);
        }
    }
}
