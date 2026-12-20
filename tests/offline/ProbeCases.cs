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

    static bool Fill(byte[] data, int assigned, params ulong[] ids)
    {
        BitConverter.GetBytes(assigned).CopyTo(data, 0);
        BitConverter.GetBytes(ids.Length).CopyTo(data, 4);
        for (int i = 0; i < ids.Length; i++) BitConverter.GetBytes(ids[i]).CopyTo(data, 8 + 8 * i);
        return true;
    }

    static void CheckSnapshots()
    {
        int retries, calls = 0;
        var ids = Probe.Snapshot(data => ++calls < 3 ? Fill(data, 2, 77) : Fill(data, 1, 41), out retries);
        Check(calls == 3 && retries == 2 && ids.Length == 1 && ids[0] == 41);
        calls = 0;
        Reject(() => Probe.Snapshot(data => { calls++; return Fill(data, 2, 3); }, out retries));
        Check(calls == 3);
        foreach (var invalid in new Func<byte[], bool>[] {
            data => false, data => Fill(data, 1, 0), data => Fill(data, 0, 4),
            data => Fill(data, 2, 5, 5), data => Fill(data, 1, 4294967296),
            data => Fill(data, 129, 5), data => Fill(data, -1) })
        {
            calls = 0;
            Reject(() => Probe.Snapshot(data => { calls++; return invalid(data); }, out retries));
            Check(calls == 1);
        }
    }

    static void CheckReaders()
    {
        int lookups = 0;
        Func<bool, bool> leaf = tcp => { lookups++; return tcp; };
        Reject(() => Probe.Search(new uint[0], true, true, leaf));
        Reject(() => Probe.Search(new uint[] { 0 }, false, true, leaf));
        Reject(() => Probe.Search(new uint[129], true, true, leaf));
        Check(lookups == 0);
        foreach (bool tcp in new[] { true, false })
        {
            var ids = new uint[] { 41, 73 };
            using (var normal = Probe.Search(ids, tcp, false, leaf))
            using (var fast = Probe.Search(ids, tcp, true, leaf))
            {
                Check(!normal.Options.DirectRead && fast.Options.DirectRead == tcp);
                Check(normal.Query.QueryString == fast.Query.QueryString);
                Check(normal.Query.QueryString.EndsWith(Probe.Filter(ids), StringComparison.Ordinal));
                Check(fast.Options.Timeout == TimeSpan.FromSeconds(4) && !fast.Options.Rewindable);
            }
        }
        Check(lookups == 2);
        Reject(() => Probe.Search(new uint[] { 17 }, true, true,
                                  value => { throw new InvalidOperationException(); }));
    }

    static void CheckTiming()
    {
        long tick = Stopwatch.Frequency;
        var counts = Probe.NewTotals();
        // Overlap: TCP waits longer in the queue, UDP takes longer to read.
        var tcp = new Probe.Table { Start = 4*tick, End = 5*tick, Direct = false };
        var udp = new Probe.Table { Start = 2*tick, End = 6*tick, Direct = true };
        Probe.Timings(counts, tick, 7*tick, tcp, udp);
        Check(counts["tcp_queue_us"] == 3000000 && counts["tcp_us"] == 1000000);
        Check(counts["udp_queue_us"] == 1000000 && counts["udp_us"] == 4000000);
        Check(counts["join_us"] == 6000000 && counts["tcp_direct"] == 0 && counts["udp_direct"] == 1);
        Reject(() => Probe.Timings(counts, 3*tick, 7*tick, tcp, udp));
        Reject(() => Probe.Timings(counts, tick, 5*tick, tcp, udp));
        tcp.End = tcp.Start - 1;
        Reject(() => Probe.Timings(counts, tick, 7*tick, tcp, udp));
        Check(Probe.Micros(tick, tick) == 0);
        Reject(() => Probe.Micros(tick, tick - 1));
    }

    static void CheckRecheck()
    {
        // Ignore the out parameter on failure. Never infer exit from a failed wait.
        Check(Probe.MemberFailure(false, false, 0) == "gone_unknown");
        Check(Probe.MemberFailure(false, true, 258) == "gone_unknown");
        Check(Probe.MemberFailure(true, false, 0) == "gone_outside");
        Check(Probe.MemberFailure(true, true, 0) == "gone_exited");
        Check(Probe.MemberFailure(true, true, uint.MaxValue) == "gone_unknown");
        Check(Probe.MemberFailure(true, true, 128) == "gone_unknown");
        Check(Probe.MemberFailure(true, true, 258) == null);
        var counts = Probe.NewTotals();
        var hits = new List<string> { "remote", "udp" };
        Probe.Tally(counts, Probe.MemberFailure(true, true, 0), null, hits);
        Probe.Tally(counts, Probe.MemberFailure(true, false, 258), null, hits);
        Probe.Tally(counts, Probe.MemberFailure(true, true, 258), null, hits);
        Probe.Tally(counts, Probe.MemberFailure(false, false, 0), null, hits);
        Check(counts["gone_exited"] == 1 && counts["gone_outside"] == 1 &&
              counts["gone_identity"] == 1 && counts["gone_unknown"] == 1);
        Check(counts["gone"] == 4 && counts["stale"] == 8 && counts["seen"] == 0);
        Check(counts["remote"] == 0 && counts["udp"] == 0 && counts["unknown"] == 0);
        Probe.Tally(counts, null, "other", hits);
        Check(counts["other"] == 1 && counts["hits_other"] == 2 && counts["seen"] == 1);
        Check(counts["remote"] == 1 && counts["udp"] == 1 && counts["gone"] == 4 && counts["stale"] == 8);
        Probe.Tally(counts, null, null, new List<string>());
        Check(counts["gone_identity"] == 2 && counts["gone"] == 5 && counts["stale"] == 8);
    }

    public static int Main()
    {
        CheckSnapshots();
        CheckReaders();
        CheckTiming();
        CheckRecheck();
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
            var empty = Probe.Measure(job);
            Check(empty.Count == 32 && empty["seen"] == 0 && empty["member_us"] >= 0);
            foreach (string key in new[] { "tcp_queue_us", "tcp_us", "udp_queue_us", "udp_us", "join_us",
                "recheck_us", "tcp_direct", "udp_direct", "gone", "gone_exited", "gone_outside",
                "gone_identity", "gone_unknown" }) Check(empty[key] == 0);
            Reject(() => Probe.Measure(IntPtr.Zero));
        }
        finally { CloseHandle(job); }
        Console.WriteLine("PASS offline probe cases");
        return 0;
    }
}
