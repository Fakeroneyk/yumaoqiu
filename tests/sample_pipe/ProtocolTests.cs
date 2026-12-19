using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading;

// Only generated wire messages, byte patterns and in-memory streams.
internal static class ProtocolTests
{
    static readonly string Archive = new string('a', 32);
    static readonly string Operation = new string('b', 32);
    static readonly string Id = new string('c', 32);
    static readonly string Fingerprint = new string('d', 64);
    static readonly string Other = new string('e', 64);
    static readonly StatusReply Status = new StatusReply {
        Ok = true, ArchiveId = Archive, Revision = 8, ReadOnly = true
    };
    static readonly string Target = "\"operation\":\"" + Operation + "\"";
    static readonly string Source = "\"fingerprint\":\"" + Fingerprint + "\"";
    static readonly string Detail = "," + Source + ",\"stream\":31,\"frames\":1024,\"size\":67108864" +
        ",\"startTicks\":\"50\",\"stopTicks\":\"600050\",\"firstPts\":\"-30\"";
    static readonly string Tail = "," + Source + ",\"stream\":0,\"frames\":1,\"size\":1" +
        ",\"startTicks\":\"9223372036854775806\",\"stopTicks\":\"9223372036854775807\"," +
        "\"firstPts\":\"9007199254740993\"";
    static readonly SampleRequest Poll = SampleRequest.Poll(Id, Status, Operation, Fingerprint);
    static int checks;
    static string group;

    static void Check(bool ok)
    {
        if (!ok) throw new Exception();
        checks++;
    }

    static void Reject(Action action)
    {
        try { action(); }
        catch (InvalidDataException) { checks++; return; }
        throw new Exception();
    }

    static string Result(string state, string fields = "")
    {
        return "{\"state\":\"" + state + "\"," + Target + fields + "}";
    }

    static string Ok(string result, string id = null)
    {
        return "{\"ok\":true,\"id\":\"" + (id ?? Id) + "\",\"rev\":8,\"result\":" + result + "}\n";
    }

    static SampleReply Read(SampleRequest request, string line)
    {
        using (var stream = new MemoryStream(Encoding.UTF8.GetBytes(line)))
            return request.Read(stream);
    }

    static SampleReply Ready(string detail = null)
    {
        return Read(Poll, Ok(Result("ready", detail ?? Detail)));
    }

    static void Wire(SampleRequest request, string op, string body, string id = null, string rev = "8")
    {
        string expected = "{\"v\":1,\"op\":\"sample." + op + "\",\"id\":\"" + (id ?? Id) +
            "\",\"archive\":\"" + Archive + "\",\"rev\":" + rev + ",\"body\":{" + body + "}}\n";
        var copy = request.Bytes;
        copy[0] = 0;
        Check(Encoding.ASCII.GetString(request.Bytes) == expected);
    }

    static void Requests()
    {
        var state = new StatusReply { Ok = true, ArchiveId = Archive };
        Wire(SampleRequest.Open(Operation, state, Fingerprint, 0), "open", Source + ",\"positionMs\":0", Operation, "0");
        state.Revision = 999999999999L;
        Wire(SampleRequest.Open(Operation, state, Fingerprint, 9007199254740991L),
            "open", Source + ",\"positionMs\":9007199254740991", Operation, "999999999999");
        var captured = SampleRequest.Poll(Id, state, Operation, Fingerprint);
        state.Revision = 8;
        Check(Read(captured, Ok(Result("running")).Replace(":8", ":999999999999")).Revision == 999999999999L);
        Reject(() => Read(captured, Ok(Result("running"))));
        state.Revision = 999999999999L;
        Wire(SampleRequest.Open(Operation, Status, Fingerprint, null), "open", Source + ",\"positionMs\":\"end\"", Operation);
        Wire(Poll, "poll", Target);
        Wire(SampleRequest.Close(Id, Status, Operation), "close", Target);
        var ready = Ready();
        Wire(SampleRequest.Block(Id, Status, ready, 262143, 2), "read", Target + ",\"offset\":262143,\"count\":2");
        Wire(SampleRequest.Frame(Id, Status, ready, 1200000), "frame", Target + ",\"ticks\":1200000");
        Reject(() => SampleRequest.Open(Id, null, Fingerprint, 0));
        Reject(() => SampleRequest.Open(Id, Status, Fingerprint, -1));
        Reject(() => SampleRequest.Open(Id, Status, Fingerprint, 9007199254740992L));
        Reject(() => SampleRequest.Close(Operation, Status, Operation));
        Reject(() => SampleRequest.Block(Id, Status, null, 0, 1));
        Reject(() => SampleRequest.Frame(Id, Status, Read(Poll, Ok(Result("running"))), 0));
        Reject(() => SampleRequest.Block(Id, state, ready, 0, 1));
        state.Revision = 8;
        state.ArchiveId = Id;
        Reject(() => SampleRequest.Frame(Id, state, ready, 0));
        state.ArchiveId = Archive;
        state.Ok = false;
        Reject(() => SampleRequest.Close(Id, state, Operation));
        state.Ok = true;
        foreach (long rev in new[] { -1L, 1000000000000L, Int64.MaxValue })
        {
            state.Revision = rev;
            Reject(() => SampleRequest.Poll(Id, state, Operation, Fingerprint));
        }
        state.Revision = 8;
        foreach (string bad in new[] { null, "", "z", Id + "\n", Id.ToUpperInvariant(),
            Id.Substring(1), Id.Substring(1) + "g", Id.Substring(1) + "\"", Id.Substring(1) + "\0" })
        {
            state.ArchiveId = bad;
            Reject(() => SampleRequest.Open(Operation, state, Fingerprint, 1));
            Reject(() => SampleRequest.Open(bad, Status, Fingerprint, 1));
            Reject(() => SampleRequest.Close(Id, Status, bad));
            Reject(() => SampleRequest.Open(Operation, Status, bad + Fingerprint.Substring(32), 1));
            Reject(() => SampleRequest.Poll(Id, Status, Operation, bad));
        }
    }

    // All fields here have scalar values. Missing, duplicate and mistyped values must fail.
    static void Fields(SampleRequest request, string result, string id = null)
    {
        foreach (string field in result.Substring(1, result.Length - 2).Split(','))
        {
            Reject(() => Read(request, Ok(result.Replace("," + field, "").Replace(field + ",", ""), id)));
            Reject(() => Read(request, Ok(result.Replace("}", "," + field + "}"), id)));
            foreach (string value in new[] { "false", "true", "null", "1.0", "1e2", "[]", "{}" })
                Reject(() => Read(request, Ok(result.Replace(field, field.Split(':')[0] + ":" + value), id)));
        }
    }

    static void States()
    {
        var open = SampleRequest.Open(Operation, Status, Fingerprint, 1234);
        var close = SampleRequest.Close(Id, Status, Operation);
        string running = Result("running");
        Check(Read(open, Ok(running, Operation)).State == "running");
        Fields(open, running, Operation);
        foreach (string state in new[] { "running", "closing", "closed" })
        {
            var reply = Read(Poll, Ok(Result(state)));
            Check(reply.Ok && reply.State == state && reply.Operation == Operation && reply.Revision == 8);
            if (state != "running") Check(Read(close, Ok(Result(state))).State == state);
            if (state != "running") Reject(() => Read(open, Ok(Result(state), Operation)));
            Reject(() => Read(Poll, Ok(Result(state, "," + Source))));
        }
        Reject(() => Read(close, Ok(running)));
        Reject(() => Read(close, Ok(Result("ready", Detail))));
        Reject(() => Read(open, Ok(Result("ready", Detail), Operation)));
        foreach (string wrong in new[] { "failed", "stopped", "cancelled", "ready", "block", "frame", "RUNNING", "" })
            Reject(() => Read(Poll, Ok(Result(wrong))));
        string good = Ok(running);
        foreach (string bad in new[] { good.Replace(Id, Operation), good.Replace(Operation, Id),
            good.Replace(":8", ":7"), good.Replace(":8", ":08"), good.Replace(":8", ":1000000000000"),
            good.Replace(":8", ":true"), good.Replace(":8", ":8.0"), good.Replace(":8", ":\"8\""),
            good.Replace(",\"rev\":8", ""), good.Replace(":8", ":8,\"rev\":8"),
            good.Replace("true", "false"), good.Replace("true", "1"), good.Replace("true", "tr ue"),
            good.Replace("\"ok\":true,", ""), good.Replace("\"id\":\"" + Id + "\",", ""),
            good.Replace("\"result\":", "\"path\":"), good.Replace("\"result\":", "\"hint\":\"busy\",\"result\":"),
            good.Replace("running", @"r\u0075nning"), good.Replace("running", "running\t"),
            good.Replace("\"operation\"", "\"file\"") })
            Reject(() => Read(Poll, bad));
    }

    static void Metadata()
    {
        var full = Ready();
        Check(full.Ok && full.State == "ready" && full.Fingerprint == Fingerprint && full.Stream == 31 &&
            full.Frames == 1024 && full.Size == 67108864 && full.FirstPts == -30 &&
            full.StartTicks == 50 && full.StopTicks == 600050);
        var tail = Ready(Tail);
        Check(tail.Size == 1 && tail.StopTicks == Int64.MaxValue && tail.FirstPts == 9007199254740993L);
        string reordered = "{" + Detail.Substring(1) + ",\"state\":\"ready\"," + Target + "}";
        Check(Read(Poll, Ok(reordered)).FirstPts == full.FirstPts);
        Check(Ready(Detail.Replace("\"50\"", "\"0\"").Replace("600050", "600000")
            .Replace("-30", "-9223372036854775807")).FirstPts == -Int64.MaxValue);
        Fields(Poll, Result("ready", Detail));
        foreach (string bad in new[] { Detail.Replace(Fingerprint, Other), Detail.Replace("31", "32"),
            Detail.Replace("31", "-1"), Detail.Replace("1024", "1025"), Detail.Replace("1024", "0"),
            Detail.Replace("67108864", "0"), Detail.Replace("67108864", "67108865"),
            Detail.Replace("600050", "600051"), Detail.Replace("600050", "50"), Detail.Replace("600050", "49"),
            Detail.Replace("\"50\"", "\"-1\""), Detail.Replace("\"-30\"", "-30"),
            Detail.Replace("600050", "51"), Detail.Replace("-30", "9223372036854775807"),
            Detail.Replace("-30", "-9223372036854775758"),
            Detail + ",\"ticks\":0", Detail + ",\"path\":\"private\"" })
            Reject(() => Ready(bad));
        foreach (string wrong in new[] { "01", "-0", "+3", "-03", " 0", "0 ", "", "0.0", "1e2", "0\0",
            "-9223372036854775808", "-9223372036854775809", "9223372036854775808", "９", "٠" })
        {
            Reject(() => Ready(Detail.Replace("-30", wrong)));
            Reject(() => Ready(Detail.Replace("600050", wrong)));
        }
    }

    static string Block(string data, long offset = 0, int count = 1)
    {
        return Result("block", ",\"offset\":" + offset + ",\"count\":" + count + ",\"data\":\"" + data + "\"");
    }

    static void Blocks()
    {
        var ready = Ready();
        var one = SampleRequest.Block(Id, Status, ready, 0, 1);
        var last = SampleRequest.Block(Id, Status, ready, 67108863, 1);
        Check(Read(one, Ok(Block("AA=="))).Data[0] == 0);
        Check(Read(last, Ok(Block("/w==", 67108863))).Data[0] == 255);
        var big = new byte[262144];
        for (int i = 0; i < big.Length; i++) big[i] = (byte)(i % 256);
        var maximum = SampleRequest.Block(Id, Status, ready, 262143, big.Length);
        string data = Convert.ToBase64String(big);
        var reply = Read(maximum, Ok(Block(data, 262143, big.Length)));
        Check(reply.State == "block" && reply.Offset == 262143 && reply.Count == big.Length &&
              Convert.ToBase64String(reply.Data) == data);
        Reject(() => Read(maximum, Ok(Block(data + "AAAA", 262143, big.Length))));
        Fields(one, Block("AA=="));
        foreach (long offset in new[] { -1L, 67108864, Int64.MaxValue })
            Reject(() => SampleRequest.Block(Id, Status, ready, offset, 1));
        foreach (int count in new[] { -1, 0, 262145, Int32.MaxValue })
            Reject(() => SampleRequest.Block(Id, Status, ready, 0, count));
        Reject(() => SampleRequest.Block(Id, Status, ready, 67108863, 2));
        foreach (string bad in new[] { "", "AB==", "/x==", "AA=", "A ==", "AA== ", "AAAA", "AA==\t",
            "_w==", "-w==", "????", "AAA=", "AA==AA==", "AA==\n" })
            Reject(() => Read(one, Ok(Block(bad))));
        Reject(() => Read(one, Ok(Block("AA==", 1))));
        Reject(() => Read(one, Ok(Block("AA==", 0, 2))));
        Reject(() => Read(one, Ok(Result("running"))));
        Reject(() => Read(Poll, Ok(Block("AA=="))));

        // The actual Sample method borrows an in-memory exchange. When the
        // core exits after parsing, the caller never receives the decoded data.
        var client = new CoreClient();
        client.Line = Ok(Block("/w=="));
        var accepted = client.Sample(one);
        Check(accepted.Data == client.Observed && accepted.Data[0] == 255);
        client.FailAfterRead = true;
        try { client.Sample(one); throw new Exception(); }
        catch (IOException) { Check(client.Before == 255 && client.Observed[0] == 0); }
        Check(accepted.Data[0] == 255);
        client.FailAfterRead = false;
        string prefix = "{\"result\":" + Block("/w==") + ",\"ok\":true,\"id\":\"" + Id + "\",\"rev\":";
        client.Line = prefix + "8}\n";
        Check(client.Sample(one).Data[0] == 255);
        foreach (string ending in new[] { "9}\n", "8,\"unexpected\":1}\n", "8}!\n", "8,\"ok\":true}\n" })
        {
            client.Line = prefix + ending;
            Reject(() => client.Sample(one));
            Check(client.Observed == null);
        }
    }

    static string Frame(string pts, long ticks, int stream = 31)
    {
        return Result("frame", "," + Source + ",\"stream\":" + stream + ",\"ticks\":" +
            ticks + ",\"pts\":\"" + pts + "\"");
    }

    static void Frames()
    {
        var ready = Ready();
        var half = SampleRequest.Frame(Id, Status, ready, 1);
        var end = SampleRequest.Frame(Id, Status, ready, 1200000);
        var tail = Ready(Tail);
        var single = SampleRequest.Frame(Id, Status, tail, 2);
        Check(Read(SampleRequest.Frame(Id, Status, ready, 0), Ok(Frame("-30", 0))).Pts == -30);
        var reply = Read(half, Ok(Frame("-30", 1)));
        Check(reply.State == "frame" && reply.Stream == 31 && reply.Ticks == 1 &&
            reply.Pts == -30 && reply.Fingerprint == Fingerprint);
        Check(Read(end, Ok(Frame("599969", 1200000))).Pts == 599969);
        Check(Read(single, Ok(Frame("9007199254740993", 2, 0))).Pts == tail.FirstPts);
        var pair = Ready(Detail.Replace("1024", "2").Replace("600050", "52").Replace("-30", "-1"));
        var lastHalf = SampleRequest.Frame(Id, Status, pair, 3);
        Check(Read(lastHalf, Ok(Frame("0", 3))).Pts == 0);
        Reject(() => Read(lastHalf, Ok(Frame("-1", 3))));
        Fields(half, Frame("-30", 1));
        Reject(() => SampleRequest.Frame(Id, Status, ready, -1));
        Reject(() => SampleRequest.Frame(Id, Status, ready, 1200001));
        Reject(() => SampleRequest.Frame(Id, Status, tail, 3));
        foreach (string wrong in new[] { "-31", "-29", "-030", "-9223372036854775808", "9223372036854775807" })
            Reject(() => Read(half, Ok(Frame(wrong, 1))));
        Reject(() => Read(half, Ok(Frame("-30", 1, 30))));
        Reject(() => Read(half, Ok(Frame("-30", 1).Replace(Fingerprint, Other))));
        Reject(() => Read(half, Ok(Frame("-30", 0))));
        Reject(() => Read(half, Ok(Block("AA=="))));
        Reject(() => Read(end, Ok(Frame("599970", 1200000))));
        Reject(() => Read(end, Ok(Frame("-30", 1200000))));
        Reject(() => Read(Poll, Ok(Frame("-30", 1))));

        // Enumerate all frame-start patterns in short windows, including held
        // frames. Walk the concrete display schedule at half-tick resolution.
        for (int duration = 1; duration <= 7; duration++)
        {
            for (int mask = 1; mask < (1 << duration); mask += 2)
            {
                int count = 0;
                for (int i = 0; i < duration; i++) if ((mask & (1 << i)) != 0) count++;
                var window = Ready(Detail.Replace("1024", count.ToString())
                    .Replace("600050", (50 + duration).ToString()).Replace("-30", "-3"));
                int pts = -3;
                for (int at = 0; at <= 2 * duration; at++)
                {
                    if (at % 2 == 0 && (mask & (1 << (at / 2))) != 0) pts = at / 2 - 3;
                    var request = SampleRequest.Frame(Id, Status, window, at);
                    Check(Read(request, Ok(Frame(pts.ToString(), at))).Pts == pts);
                }
            }
        }
    }

    static string Error(string code, string hint, bool retry)
    {
        return "{\"id\":\"" + Id + "\",\"ok\":false,\"error\":\"" + code + "\",\"hint\":\"" +
            hint + "\",\"retry\":" + (retry ? "true" : "false") + "}\n";
    }

    static void Errors()
    {
        foreach (string pair in new[] { "INVALID invalid", "INVALID format", "DENIED denied", "DENIED expired",
            "DENIED cancelled", "CONFLICT changed", "CONFLICT conflict", "BUSY busy", "NO_SPACE space",
            "STALE stale", "MISSING missing", "MISSING origin", "UNAVAILABLE timeout", "UNAVAILABLE tool",
            "UNAVAILABLE archive", "UNAVAILABLE origin" })
        {
            string[] parts = pair.Split(' ');
            string code = parts[0], hint = parts[1];
            bool retry = code != "INVALID" && code != "DENIED" && code != "CONFLICT";
            var reply = Read(Poll, Error(code, hint, retry));
            Check(!reply.Ok && reply.State == "failed" && reply.Error == code && reply.Hint == hint &&
                reply.Retry == retry && reply.Data == null);
            if (pair == "UNAVAILABLE archive") Check(!Read(Poll, Error(code, hint, false)).Retry);
            else Reject(() => Read(Poll, Error(code, hint, !retry)));
            Reject(() => Read(Poll, Error(code, hint == "busy" ? "stale" : "busy", retry)));
        }
        string line = Error("BUSY", "busy", true);
        foreach (string bad in new[] { line.Replace(Id, Operation), line.Replace("BUSY", "OTHER"),
            line.Replace("busy", "private"), line.Replace("true", "1"), line.Replace("false", "true"),
            line.Replace("true", "true,\"rev\":8"), line.Replace("true", "true,\"retry\":true"),
            line.Replace("true", "true,\"result\":" + Result("running")), line.Replace(",\"retry\":true", "") })
            Reject(() => Read(Poll, bad));
    }

    sealed class Split : MemoryStream
    {
        internal Split(string wire) : base(Encoding.ASCII.GetBytes(wire)) {}
        public override int Read(byte[] buffer, int offset, int count)
        {
            return base.Read(buffer, offset, (Length - Position <= count) ? 1 : count);
        }
    }

    // Observe the actual buffers passed to Stream.Read, including each
    // generation of the growing line. Do not inspect a copy after cleanup.
    sealed class TrackedInput : MemoryStream
    {
        readonly List<byte[]> buffers = new List<byte[]>();
        readonly byte[] source;
        readonly int step, failAt;
        internal readonly IOException Fault = new IOException();

        internal TrackedInput(string wire, int step, int failAt)
            : this(Encoding.UTF8.GetBytes(wire), step, failAt) {}

        TrackedInput(byte[] bytes, int step, int failAt) : base(bytes)
        {
            source = bytes;
            this.step = step;
            this.failAt = failAt;
        }

        static bool Empty(byte[] buffer) { return Array.TrueForAll(buffer, b => b == 0); }

        public override int Read(byte[] buffer, int offset, int count)
        {
            if (offset != Position || count != 4096) throw new Exception();
            if (buffers.Count == 0 || buffers[buffers.Count-1] != buffer)
            {
                if (buffers.Count != 0) Check(Empty(buffers[buffers.Count-1]));
                buffers.Add(buffer);
                // At growth, the prefix must still contain the original wire.
                for (int i = 0; i < offset; i++)
                    if (buffer[i] != source[i]) throw new Exception();
            }
            if (Position == failAt)
            {
                buffer[offset] = buffer[offset+count-1] = 255;
                throw Fault;
            }
            return base.Read(buffer, offset, Math.Min(step, count));
        }

        internal void Verify()
        {
            Check(buffers.Count > 0 && buffers.Count <= 10 && buffers[0].Length == 4096);
            Check(buffers.TrueForAll(b => b.Length <= 1048576 + 1 + 4096 && Empty(b)));
        }
    }

    static void ObserveLine(string wire, bool ok, int step = 4096, int failAt = -1)
    {
        using (var input = new TrackedInput(wire, step, failAt))
        {
            if (failAt >= 0)
            {
                try { Poll.Read(input); throw new Exception(); }
                catch (IOException error) { Check(error == input.Fault); }
            }
            else if (ok) Check(Poll.Read(input).State == "running");
            else Reject(() => Poll.Read(input));
            input.Verify();
        }
    }

    static void BufferLifetime(string line, string max)
    {
        string body = line.TrimEnd('\n');
        string split = body.PadRight(4095) + "\r\n";
        ObserveLine(line, true);
        ObserveLine(line, true, 1);
        ObserveLine(split, true);
        ObserveLine(max + "\n", true);
        ObserveLine(max + "\r\n", true);
        ObserveLine(max + " ", false);
        ObserveLine(max + "\r", false);
        ObserveLine(max + "\rX\n", false);
        ObserveLine(body.PadRight(8193), false);
        ObserveLine(body.PadRight(8193) + "\u00e9\n", false);
        ObserveLine(body.PadRight(8193) + "\n" + line, false);
        ObserveLine(body.PadRight(8193).Replace(Id, Operation) + "\n", false);
        ObserveLine(line, false, 4096, 0);
        ObserveLine(max, false, 4096, 16384);
        var request = SampleRequest.Block(Id, Status, Ready(), 0, 1);
        using (var input = new TrackedInput(Ok(Block("/w==")), 7, -1))
        {
            var reply = request.Read(input);
            input.Verify();
            Check(reply.Data.Length == 1 && reply.Data[0] == 255);
        }
    }

    static void Framing()
    {
        string line = Ok(Result("running"));
        string max = line.TrimEnd('\n').PadRight(1048576);
        Check(Read(Poll, max + "\n").State == "running");
        using (var stream = new Split(max + "\r\n"))
            Check(Poll.Read(stream).State == "running");
        foreach (string wrong in new[] { max + " \n", max + " ", line.TrimEnd('\n'), "\ufeff" + line,
            line + line, line + "x", "\n", line.Replace("\n", "\r\r\n"), line.Replace("\n", "{}\n") })
            Reject(() => Read(Poll, wrong));
        for (int i = 0; i < line.Length - 1; ++i)
            Reject(() => Read(Poll, line.Substring(0, i) + "\n"));
        BufferLifetime(line, max);
    }

    static void Run(string name, Action cases)
    {
        group = name;
        int before = checks;
        cases();
        Console.WriteLine(name + "=" + (checks - before));
    }

    static int Main()
    {
        try
        {
            Thread.CurrentThread.CurrentCulture = new CultureInfo("tr-TR");
            Run("requests", Requests);
            Run("states", States);
            Run("ready", Metadata);
            Run("blocks", Blocks);
            Run("frames", Frames);
            Run("errors", Errors);
            Run("framing", Framing);
            Console.WriteLine("checks=" + checks);
            return 0;
        }
        catch (Exception e)
        {
            Console.WriteLine(group + " failure=" + (checks + 1) + " " + e.GetType().Name);
            return 1;
        }
    }
}

// Test-only transport for the production SampleClient partial class.
internal sealed partial class CoreClient
{
    internal string Line;
    internal bool FailAfterRead;
    internal byte[] Observed;
    internal byte Before;

    T Exchange<T>(byte[] request, Func<Stream,T> read)
    {
        Observed = null;
        using (var input = new MemoryStream(Encoding.ASCII.GetBytes(Line)))
        {
            T result = read(input);
            Observed = ((SampleReply)(object)result).Data;
            Before = Observed[0];
            if (FailAfterRead) throw new IOException();
            return result;
        }
    }
}
