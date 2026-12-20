// TEST-106B b4. Local read-only helper. Its sole argument is an inherited
// JOB_OBJECT_QUERY handle. Never enumerate machine-wide processes or sockets.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Management;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;

internal static class Probe
{
    const uint QueryAndWait = 0x1000 | 0x100000;
    const int ProcessIdList = 3;
    const int Limit = 128;

    [DllImport("kernel32.dll")] static extern bool QueryInformationJobObject(
        IntPtr job, int type, [Out] byte[] buffer, int length, IntPtr returned);
    [DllImport("kernel32.dll")] static extern bool IsProcessInJob(
        IntPtr process, IntPtr job, out bool inside);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(
        uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern bool QueryFullProcessImageName(IntPtr process, int flags, StringBuilder path, ref int size);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr process, int delay);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);

    internal static string MemberFailure(bool queried, bool inside, uint wait)
    {
        if (!queried) return "gone_unknown";
        if (!inside) return "gone_outside";
        if (wait == 0) return "gone_exited"; // WAIT_OBJECT_0 on the held process handle.
        return wait == 258 ? null : "gone_unknown"; // Only WAIT_TIMEOUT confirms still running.
    }

    static string MemberFailure(IntPtr job, IntPtr handle)
    {
        bool inside;
        bool queried = IsProcessInJob(handle, job, out inside);
        uint wait = queried && inside ? WaitForSingleObject(handle, 0) : uint.MaxValue;
        return MemberFailure(queried, inside, wait);
    }

    internal static IntPtr OpenMember(IntPtr job, uint pid)
    {
        var process = OpenProcess(QueryAndWait, false, pid);
        if (process == IntPtr.Zero || MemberFailure(job, process) == null) return process;
        CloseHandle(process);
        return IntPtr.Zero;
    }

    static string Role(IntPtr process)
    {
        var capacity = 2048;
        var path = new StringBuilder(capacity);
        if (!QueryFullProcessImageName(process, 0, path, ref capacity)) return null;
        switch (Path.GetFileName(path.ToString()).ToLowerInvariant())
        {
            case "rallylens.exe":
            case "privacywindow.exe": return "host";
            case "rallycore.exe": return "core";
            case "msedgewebview2.exe": return "webview";
            default: return "other";
        }
    }

    internal static string Tcp(int state, string remote)
    {
        if (state == 2) return "listen";
        if (state == 100) return "bound";
        IPAddress address;
        if (state < 1 || state > 12 || !IPAddress.TryParse(remote, out address)) return "unknown";
        if (address.IsIPv4MappedToIPv6) address = address.MapToIPv4();
        if (address.Equals(IPAddress.Any) || address.Equals(IPAddress.IPv6Any)) return "unknown";
        return IPAddress.IsLoopback(address) ? "loop" : "remote";
    }

    internal static string Filter(IEnumerable<uint> owners)
    {
        var ids = owners.ToArray();
        if (ids.Length < 1 || ids.Length > Limit || ids.Contains(0u)) throw new InvalidOperationException();
        return " WHERE " + String.Join(" OR ", ids.Select(
            id => "OwningProcess=" + id.ToString(CultureInfo.InvariantCulture)));
    }

    internal static void Add(Dictionary<uint, List<string>> rows, uint owner, string category)
    {
        if (!rows.ContainsKey(owner)) throw new InvalidOperationException();
        rows[owner].Add(category);
    }

    const string Scope = @"root\StandardCimv2";
    const string TcpClass = "MSFT_NetTCPConnection", UdpClass = "MSFT_NetUDPEndpoint";

    // DirectRead excludes subclasses. Only use it on a leaf. Check the schema
    // once per reader lifetime, never enumerate unfiltered endpoint instances.
    static bool IsLeaf(string name)
    {
        using (var type = new ManagementClass(Scope, name, null))
        using (var children = type.GetSubclasses(new EnumerationOptions {
            Timeout = TimeSpan.FromSeconds(4), Rewindable = false
        }))
        {
            foreach (ManagementBaseObject child in children)
            using (child) return false;
        }
        return true;
    }

    static readonly Lazy<bool> TcpLeaf = new Lazy<bool>(() => IsLeaf(TcpClass));
    static readonly Lazy<bool> UdpLeaf = new Lazy<bool>(() => IsLeaf(UdpClass));

    internal static ManagementObjectSearcher Search(uint[] ids, bool tcp, bool preferDirect,
                                                    Func<bool, bool> leaf)
    {
        string select = tcp ? "SELECT OwningProcess, State, RemoteAddress FROM " + TcpClass
                            : "SELECT OwningProcess FROM " + UdpClass;
        string query = select + Filter(ids);
        bool direct = preferDirect && leaf(tcp);
        var search = new ManagementObjectSearcher(Scope, query);
        search.Options.Timeout = TimeSpan.FromSeconds(4);
        search.Options.Rewindable = false;
        search.Options.DirectRead = direct;
        return search;
    }

    internal sealed class Table
    {
        internal long Start, End;
        internal bool Direct;
        internal Dictionary<uint, List<string>> Rows;
    }

    static Table Query(uint[] ids, bool tcp, bool preferDirect)
    {
        long start = Stopwatch.GetTimestamp();
        var rows = ids.ToDictionary(id => id, id => new List<string>());
        bool direct;
        using (var search = Search(ids, tcp, preferDirect, t => (t ? TcpLeaf : UdpLeaf).Value))
        {
            direct = search.Options.DirectRead;
            using (var result = search.Get())
            foreach (ManagementBaseObject row in result)
            using (row)
            {
                uint owner = Convert.ToUInt32(row["OwningProcess"], CultureInfo.InvariantCulture);
                if (!rows.ContainsKey(owner)) throw new InvalidOperationException();
                Add(rows, owner, tcp ? Tcp(Convert.ToInt32(row["State"], CultureInfo.InvariantCulture),
                                          row["RemoteAddress"] as string) : "udp");
            }
        }
        return new Table { Start = start, End = Stopwatch.GetTimestamp(), Direct = direct, Rows = rows };
    }

    internal static int Micros(long start, long end)
    {
        if (end < start) throw new InvalidOperationException();
        return checked((int)((end - start) * 1000000L / Stopwatch.Frequency));
    }

    internal static void Timings(Dictionary<string, int> totals, long queued, long joined, Table tcp, Table udp)
    {
        if (tcp.End > joined || udp.End > joined) throw new InvalidOperationException();
        totals["join_us"] = Micros(queued, joined);
        totals["tcp_queue_us"] = Micros(queued, tcp.Start);
        totals["udp_queue_us"] = Micros(queued, udp.Start);
        totals["tcp_us"] = Micros(tcp.Start, tcp.End);
        totals["udp_us"] = Micros(udp.Start, udp.End);
        totals["tcp_direct"] = tcp.Direct ? 1 : 0;
        totals["udp_direct"] = udp.Direct ? 1 : 0;
    }

    // A member can exit during a successful enumeration. Never combine two
    // responses, use a partial ID list, or retry an actual API failure.
    internal static uint[] Snapshot(Func<byte[], bool> fill, out int retries)
    {
        for (retries = 0; retries <= 2; retries++)
        {
            var data = new byte[8 + Limit * 8];
            if (!fill(data)) throw new InvalidOperationException();
            int assigned = BitConverter.ToInt32(data, 0), count = BitConverter.ToInt32(data, 4);
            if (count < 0 || assigned < count || assigned > Limit) throw new InvalidOperationException();
            var ids = new uint[count];
            var distinct = new HashSet<uint>();
            for (int i = 0; i < count; i++)
            {
                ulong value = BitConverter.ToUInt64(data, 8 + i * 8);
                if (value == 0 || value > uint.MaxValue || !distinct.Add((uint)value))
                    throw new InvalidOperationException();
                ids[i] = (uint)value;
            }
            if (count == assigned) return ids;
        }
        throw new InvalidOperationException();
    }

    internal static Dictionary<string, int> NewTotals()
    {
        return ("seen missed gone stale host core webview other " +
                "hits_host hits_core hits_webview hits_other listen bound loop remote unknown udp retries " +
                "member_us tcp_queue_us tcp_us udp_queue_us udp_us join_us recheck_us tcp_direct udp_direct " +
                "gone_exited gone_outside gone_identity gone_unknown")
                .Split(' ').ToDictionary(name => name, name => 0);
    }

    internal static void Tally(Dictionary<string, int> totals, string failure, string role, List<string> endpoints)
    {
        if (failure != null || role == null)
        {
            totals["gone"]++;
            totals[failure ?? "gone_identity"]++;
            totals["stale"] += endpoints.Count;
            return;
        }
        totals["seen"]++;
        totals[role]++;
        totals["hits_" + role] += endpoints.Count;
        foreach (var type in endpoints) totals[type]++;
    }

    internal static Dictionary<string, int> Measure(IntPtr job, bool preferDirect = false)
    {
        var totals = NewTotals();
        if (IntPtr.Size != 8 || job == IntPtr.Zero) throw new InvalidOperationException();
        int retries;
        long started = Stopwatch.GetTimestamp();
        var members = Snapshot(data => QueryInformationJobObject(
            job, ProcessIdList, data, data.Length, IntPtr.Zero), out retries);
        totals["retries"] = retries;
        var held = new Dictionary<uint, IntPtr>();
        try
        {
            foreach (uint pid in members)
            {
                var handle = OpenMember(job, pid);
                if (handle == IntPtr.Zero) totals["missed"]++;
                else held.Add(pid, handle);
            }
            totals["member_us"] = Micros(started, Stopwatch.GetTimestamp());
            if (held.Count == 0) return totals; // No unscoped fallback, even on process exit.
            var ids = held.Keys.ToArray();
            long queued = Stopwatch.GetTimestamp();
            var tcp = Task.Run(() => Query(ids, true, preferDirect));
            var udp = Task.Run(() => Query(ids, false, preferDirect));
            Task.WaitAll(tcp, udp); // Keep process handles alive until both providers have completed.
            long joined = Stopwatch.GetTimestamp();
            foreach (var pair in tcp.Result.Rows)
            {
                var process = held[pair.Key];
                var endpoints = pair.Value.Concat(udp.Result.Rows[pair.Key]).ToList();
                string failure = MemberFailure(job, process);
                string role = failure == null ? Role(process) : null;
                Tally(totals, failure, role, endpoints);
            }
            totals["recheck_us"] = Micros(joined, Stopwatch.GetTimestamp());
            Timings(totals, queued, joined, tcp.Result, udp.Result);
            return totals;
        }
        finally { foreach (var handle in held.Values) CloseHandle(handle); }
    }

    public static int Main(string[] args)
    {
        if (args.Length != 1) return 2;
        try
        {
            var job = new IntPtr(long.Parse(args[0], CultureInfo.InvariantCulture));
            var serializer = new JavaScriptSerializer();
            string command;
            while ((command = Console.ReadLine()) != null)
            {
                if (command != "sample" && command != "sample-leaf") return 2;
                Console.WriteLine(serializer.Serialize(Measure(job, command == "sample-leaf")));
            }
            CloseHandle(job);
            return 0;
        }
        catch (Exception) { return 1; } // Never print provider errors or row contents.
    }
}
