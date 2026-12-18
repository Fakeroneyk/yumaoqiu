// Pure classification and membership tests. Never query the network provider here.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;

internal static class ProbeCases
{
    [DllImport("kernel32.dll")] static extern IntPtr CreateJobObject(IntPtr security, string name);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);

    static void Check(bool condition)
    {
        if (!condition) throw new InvalidOperationException();
    }

    static void Reject(Action operation)
    {
        try { operation(); }
        catch (InvalidOperationException) { return; }
        throw new Exception("unexpected success");
    }

    public static int Main()
    {
        Check(Probe.Tcp(2, "0.0.0.0") == "listen");
        Check(Probe.Tcp(100, "::") == "bound");
        Check(Probe.Tcp(5, "127.31.22.1") == "loop");
        Check(Probe.Tcp(5, "::1") == "loop");
        Check(Probe.Tcp(5, "::ffff:127.0.0.1") == "loop");
        Check(Probe.Tcp(3, "10.0.0.1") == "remote");
        Check(Probe.Tcp(5, "2001:db8::42") == "remote");
        Check(Probe.Tcp(5, "::ffff:192.0.2.2") == "remote");
        Check(Probe.Tcp(5, "mask.invalid") == "unknown");
        Check(Probe.Tcp(5, "::") == "unknown");
        Check(Probe.Tcp(999, "127.0.0.1") == "unknown");
        Reject(() => Probe.Filter(new uint[0]));
        Reject(() => Probe.Filter(new uint[] { 0 }));
        Check(Probe.Filter(new uint[] { 43, 132 }) == " WHERE OwningProcess=43 OR OwningProcess=132");
        var rows = new Dictionary<uint, List<string>> { { 43, new List<string>() } };
        Reject(() => Probe.Add(rows, 44, "remote"));
        Check(rows[43].Count == 0);
        Probe.Add(rows, 43, "udp");
        Probe.Add(rows, 43, "remote");
        Check(String.Join(",", rows[43]) == "udp,remote");
        var job = CreateJobObject(IntPtr.Zero, null);
        Check(job != IntPtr.Zero);
        try
        {
            var outside = (uint)Process.GetCurrentProcess().Id;
            Check(Probe.OpenMember(job, outside) == IntPtr.Zero);
            Check(Probe.Measure(job)["seen"] == 0);
            Reject(() => Probe.Measure(IntPtr.Zero));
        }
        finally { CloseHandle(job); }
        Console.WriteLine("PASS offline probe cases");
        return 0;
    }
}
