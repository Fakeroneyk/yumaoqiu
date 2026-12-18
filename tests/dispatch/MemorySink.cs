using System;
using System.Diagnostics;
using System.IO;
using System.IO.MemoryMappedFiles;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

// Test assembly only. The child sees no archive path or command line control.
// This test-only memory target observes synthetic bytes and schedules barriers.
internal sealed class MemorySink : IDisposable, ISendChannel
{
    readonly string folder;
    readonly MemoryMappedFile memory;
    readonly MemoryMappedViewAccessor view;
    SendLease transfer;
    const int Capacity = 65536;
    const int Head = 256;

    static string Name(string directory)
    {
        return @"Local\RallyLens.Test." + Path.GetFileName(directory);
    }

    internal MemorySink()
    {
        folder = Path.Combine(Environment.CurrentDirectory, Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(folder);
        memory = MemoryMappedFile.CreateNew(Name(folder), Head + Capacity);
        view = memory.CreateViewAccessor();
        view.Write(0, -1);
    }

    internal MemorySink(string directory)
    {
        memory = MemoryMappedFile.OpenExisting(Name(directory));
        view = memory.CreateViewAccessor();
        view.Write(64, Process.GetCurrentProcess().Id);
        if (view.ReadInt32(44) != 0)
        {
            view.Write(8, 1);
            Thread.Sleep(5000);
        }
    }

    internal bool Start(SendLease lease, string binding)
    {
        transfer = lease;
        return StartWith(lease.Start, binding);
    }

    internal bool StartWith(Func<string, string, byte[], bool> start, string binding)
    {
        byte[] expected = Encoding.ASCII.GetBytes(binding);
        if (expected.Length != 64) throw new InvalidOperationException();
        view.WriteArray(128, expected, 0, 64);
        using (var sha = SHA256.Create())
        using (var image = File.OpenRead(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "Worker.exe")))
            return start("Worker.exe", folder, sha.ComputeHash(image));
    }

    internal void Hold(SendStage stage, int afterBytes)
    {
        view.Write(4, afterBytes);
        view.Write(0, (int)stage);
    }

    // Pause in the last adapter property read. A fresh file check must
    // follow this barrier, which never owns the final policy mutex.
    internal void HoldBinding(int offset)
    {
        view.Write(4,offset);
        view.Write(48,1);
    }
    internal void Release() { view.Write(0, -1); view.Write(48,0); }
    internal bool Arrived { get { return view.ReadInt32(8) == 1; } }
    internal int Count { get { return view.ReadInt32(12); } }
    internal int Connections { get { return view.ReadInt32(16); } }
    internal int Calls { get { return view.ReadInt32(20); } }
    internal int Pid { get { return view.ReadInt32(64); } }
    internal string Tag { get { return Name(folder); } }
    internal bool Done { get { return view.ReadInt32(24) == 1; } }
    internal void Disconnect() { view.Write(28, 1); }
    internal void ChangeTarget() { view.Write(32, 1); }
    internal void BlockAdapter() { view.Write(36, 1); }
    internal void BlockStartup() { view.Write(44, 1); }
    internal void FailedWrite(int mode) { view.Write(40, mode); }
    internal void Finish() { view.Write(24, 1); }
    internal byte[] Bytes
    {
        get
        {
            byte[] result = new byte[Count];
            view.ReadArray(Head, result, 0, result.Length);
            return result;
        }
    }

    internal bool WaitDone()
    {
        var clock = Stopwatch.StartNew();
        while ((!Done || (transfer != null && !transfer.Finished)) &&
               clock.ElapsedMilliseconds < 5000) Thread.Sleep(5);
        return Done && (transfer == null || transfer.Finished);
    }

    public string Binding
    {
        get
        {
            if (view.ReadInt32(48) == 2)
            {
                view.Write(8,1);
                var timer = Stopwatch.StartNew();
                while (view.ReadInt32(48) == 2)
                {
                    if (timer.ElapsedMilliseconds >= 4000) throw new TimeoutException();
                    Thread.Sleep(1);
                }
            }
            byte[] bytes = new byte[64];
            view.ReadArray(128, bytes, 0, bytes.Length);
            return view.ReadInt32(32) == 0 ? Encoding.ASCII.GetString(bytes) : new string('f', 64);
        }
    }

    public bool Advance(SendStage stage)
    {
        if (view.ReadInt32(28) != 0) throw new IOException();
        if (view.ReadInt32(0) == (int)stage && Count >= view.ReadInt32(4))
        {
            view.Write(8, 1);
            if (view.ReadInt32(36) == 1) Thread.Sleep(5000);
            return false;
        }
        if (stage == SendStage.Writable && view.ReadInt32(48) == 1 && Count >= view.ReadInt32(4))
            view.Write(48,2);
        if (stage == SendStage.Connect) view.Write(16, Connections + 1);
        return true;
    }

    public int Write(byte[] chunk)
    {
        int amount = Math.Min(chunk.Length, 17);
        view.Write(20, Calls + 1);
        if (view.ReadInt32(40) == 1 && Calls == 1) return 0;
        if (view.ReadInt32(40) == 2) throw new IOException();
        if (view.ReadInt32(40) == 3) return chunk.Length + 1;
        int offset = Count;
        view.WriteArray(Head + offset, chunk, 0, amount);
        view.Write(12, offset + amount);
        // An adapter must not be able to corrupt bytes of a subsequent write.
        Array.Clear(chunk, 0, chunk.Length);
        return amount;
    }

    public void Dispose()
    {
        view.Dispose();
        memory.Dispose();
    }
}
