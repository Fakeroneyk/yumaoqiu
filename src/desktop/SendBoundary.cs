using System;
using System.Diagnostics;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using Microsoft.Win32.SafeHandles;

internal enum SendOutcome { Pending, Completed, Cancelled, Expired, Revoked, Failed }

// The request and receipt belong to one host and one child. The multiwindow
// policy contains no per-send state. Children receive read-only policy access.
internal sealed class SendBoundary : IDisposable
{
    const int Header = 216, ProgressSize = 32, Version = 2;
    internal const int Limit = 65536;
    internal const int Claimed = 16, Possible = 20, Outcome = 24;
    const uint Sync = SendProcess.Synchronize, Read = SendProcess.MapRead, Write = SendProcess.MapWrite;
    const uint MutexAccess = Sync | 1;
    SafeFileHandle gate, stop, cancel, host, section, requestCheck, verified;
    MemoryMappedFile receipt;
    SendView policy;
    internal SendView Progress;
    Guid owner, id;
    long generation;
    internal long Deadline;
    internal string Binding;
    internal byte[] Body;
    internal byte[] Digest;

    internal static bool LiveDeadline(long deadline)
    {
        long now = Stopwatch.GetTimestamp();
        return deadline > now && deadline - now <= 300L * Stopwatch.Frequency;
    }

    internal void Initialize(PrivacyPolicy source, long revision, long expires, byte[] payload, string binding)
    {
        id = Guid.NewGuid();
        generation = revision;
        Deadline = expires;
        Binding = binding;
        Body = (byte[])payload.Clone();
        using (var hash = SHA256.Create()) Digest = hash.ComputeHash(Body);
        if (!source.CaptureSend(revision, delegate(Guid writer, SafeHandle memory, SafeHandle mutex, SafeHandle halt)
        {
            owner = writer;
            section = SendProcess.CopyHere(memory, Read);
            gate = SendProcess.CopyHere(mutex, MutexAccess);
            // Only the host may trip the shared stop event. HandOff reduces
            // this to SYNCHRONIZE, never EVENT_MODIFY_STATE, for the worker.
            stop = SendProcess.CopyHere(halt, Sync | 2);
        })) throw new InvalidOperationException();
        policy = SendView.Map(section, 128, false);
        cancel = SendProcess.CreateEvent(IntPtr.Zero, true, false, null);
        requestCheck = SendProcess.CreateEvent(IntPtr.Zero, false, false, null);
        verified = SendProcess.CreateEvent(IntPtr.Zero, false, false, null);
        if (cancel.IsInvalid || requestCheck.IsInvalid || verified.IsInvalid) throw new IOException();
        receipt = MemoryMappedFile.CreateNew(null, ProgressSize);
        using (var view = receipt.CreateViewAccessor())
            view.WriteArray(0, id.ToByteArray(), 0, 16);
        Progress = SendView.Map(receipt.SafeMemoryMappedFileHandle, ProgressSize, false);
    }

    internal long HandOff(SafeFileHandle process)
    {
        using (var request = MemoryMappedFile.CreateNew(null, Header + Limit))
        {
            using (var view = request.CreateViewAccessor())
            {
                view.Write(0, Version);
                view.Write(4, Body.Length);
                view.WriteArray(8, owner.ToByteArray(), 0, 16);
                view.Write(24, generation);
                view.Write(32, Deadline);
                view.WriteArray(40, id.ToByteArray(), 0, 16);
                view.Write(56, SendProcess.Give(process, gate, MutexAccess));
                view.Write(64, SendProcess.Give(process, stop, Sync));
                view.Write(72, SendProcess.Give(process, section, Read));
                view.Write(80, SendProcess.Give(process, null, Sync)); // real parent process
                view.Write(88, SendProcess.Give(process, cancel, Sync));
                view.Write(96, SendProcess.Give(process, receipt.SafeMemoryMappedFileHandle, Read | Write));
                view.WriteArray(104, Encoding.ASCII.GetBytes(Binding), 0, 64);
                view.WriteArray(168, Digest, 0, 32);
                view.Write(200, SendProcess.Give(process, requestCheck, 2)); // EVENT_MODIFY_STATE
                view.Write(208, SendProcess.Give(process, verified, Sync));
                view.WriteArray(Header, Body, 0, Body.Length);
            }
            return SendProcess.Give(process, request.SafeMemoryMappedFileHandle, Read);
        }
    }

    static SafeFileHandle Handle(SendView request, int offset)
    {
        long value = request.Number(offset);
        if (value <= 0) throw new InvalidDataException();
        return new SafeFileHandle(new IntPtr(value), true);
    }

    internal void Receive()
    {
        using (var incoming = SendProcess.Receive())
        using (var view = SendView.Map(incoming, Header + Limit, false))
        {
            int length = view.Read(4);
            if (view.Read(0) != Version || length < 1 || length > Limit) throw new InvalidDataException();
            owner = new Guid(view.Bytes(8, 16));
            generation = view.Number(24);
            Deadline = view.Number(32);
            id = new Guid(view.Bytes(40, 16));
            gate = Handle(view, 56);
            stop = Handle(view, 64);
            section = Handle(view, 72);
            host = Handle(view, 80);
            cancel = Handle(view, 88);
            requestCheck = Handle(view, 200);
            verified = Handle(view, 208);
            using (var progress = Handle(view, 96))
                Progress = SendView.Map(progress, ProgressSize, true);
            policy = SendView.Map(section, 128, false);
            Binding = Encoding.ASCII.GetString(view.Bytes(104, 64));
            if (!Regex.IsMatch(Binding, @"\A[0-9a-f]{64}\z")) throw new InvalidDataException();
            Digest = view.Bytes(168, 32);
            Body = view.Bytes(Header, length);
        }
    }

    // Check live kernel objects each time. There is no polling dependency on
    // the main window's notifications and no PID lookup that could race reuse.
    SendOutcome Check()
    {
        if (SendProcess.WaitForSingleObject(cancel, 0) != SendProcess.Timeout)
            return SendOutcome.Cancelled;
        if (SendProcess.WaitForSingleObject(stop, 0) != SendProcess.Timeout ||
            !PrivacyPolicy.StillRelaxed(policy.DangerousGetHandle(), owner, generation))
            return SendOutcome.Revoked;
        if (id == Guid.Empty || id != new Guid(Progress.Bytes(0, 16)) ||
            (host != null && SendProcess.WaitForSingleObject(host, 0) != SendProcess.Timeout))
            return SendOutcome.Failed;
        if (!LiveDeadline(Deadline)) return SendOutcome.Expired;
        return SendOutcome.Pending;
    }

    int Acquire(int milliseconds)
    {
        int result = SendProcess.WaitForSingleObject(gate, milliseconds);
        if (result != 128) return result; // WAIT_ABANDONED also grants ownership.
        if (host != null)
        {
            // A worker is forbidden to set or reset the shared policy. Exit
            // while still owning the mutex so Windows passes abandonment on
            // to the next owner. Releasing it here would erase the warning.
            Environment.Exit(5);
            throw new InvalidOperationException();
        }
        // Set before releasing. The next trusted policy read fails closed
        // even if another lease or cancellation consumed the abandonment.
        if (!SendProcess.SetEvent(stop)) throw new IOException();
        return result;
    }

    // The delegate must never wait. At most one immediate operation is
    // ordered against cancellation and every window's privacy transition.
    internal SendOutcome Guard(Func<SendOutcome> operation)
    {
        int acquired = Acquire(10);
        if (acquired != 0)
        {
            if (acquired == 128) SendProcess.ReleaseMutex(gate);
            return SendOutcome.Failed;
        }
        try
        {
            SendOutcome status = Check();
            return status == SendOutcome.Pending && operation != null ? operation() : status;
        }
        finally { SendProcess.ReleaseMutex(gate); }
    }

    internal void Cancel()
    {
        int acquired = Acquire(20);
        try { if (!SendProcess.SetEvent(cancel)) throw new IOException(); }
        finally { if (acquired == 0 || acquired == 128) SendProcess.ReleaseMutex(gate); }
    }

    internal void Pause()
    {
        SendProcess.WaitForSingleObject(cancel, 10);
    }

    // Exactly one request can be outstanding. Only the trusted host can
    // acknowledge its own disk recheck. The worker has no file handle.
    internal bool CheckRequested()
    {
        int result = SendProcess.WaitForSingleObject(requestCheck, 15);
        if (result != 0 && result != SendProcess.Timeout) throw new IOException();
        return result == 0;
    }

    internal void Acknowledge()
    {
        if (!SendProcess.SetEvent(verified)) throw new IOException();
    }

    internal SendOutcome Preflight()
    {
        SendOutcome initial = Guard(null);
        if (initial != SendOutcome.Pending) return initial;
        if (!SendProcess.SetEvent(requestCheck)) return SendOutcome.Failed;
        var clock = Stopwatch.StartNew();
        do
        {
            int result = SendProcess.WaitForSingleObject(verified, 10);
            SendOutcome current = Guard(null);
            if (current != SendOutcome.Pending || result == 0) return current;
            if (result != SendProcess.Timeout) return SendOutcome.Failed;
        }
        while (clock.ElapsedMilliseconds < 2000);
        return SendOutcome.Failed;
    }

    public void Dispose()
    {
        if (Body != null) Array.Clear(Body, 0, Body.Length);
        if (Digest != null) Array.Clear(Digest, 0, Digest.Length);
        if (Progress != null) Progress.Dispose();
        if (policy != null) policy.Dispose();
        if (receipt != null) receipt.Dispose();
        if (host != null) host.Dispose();
        if (section != null) section.Dispose();
        if (cancel != null) cancel.Dispose();
        if (requestCheck != null) requestCheck.Dispose();
        if (verified != null) verified.Dispose();
        if (stop != null) stop.Dispose();
        if (gate != null) gate.Dispose();
    }
}
