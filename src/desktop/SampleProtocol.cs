using System;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

// One native request captures its archive, revision and all expected echoes.
// Only the host supplies the operation ID, recording fingerprint and ready reply.
internal sealed class SampleRequest
{
    internal const int BlockLimit = 262144;
    internal readonly string Command, Id, ArchiveId, Operation, Fingerprint;
    internal readonly long Revision, Offset, Ticks;
    internal readonly int Count;
    internal readonly SampleReply Ready;
    readonly string wire;

    internal byte[] Bytes { get { return Encoding.ASCII.GetBytes(wire); } }
    internal SampleReply Read(Stream stream) { return DesktopProtocol.ReadSample(stream, this); }

    // A null position explicitly selects the final source frame, including a sub-ms tail.
    internal static SampleRequest Open(string id, StatusReply status, string fingerprint, long? positionMs)
    {
        return new SampleRequest("open", id, status, id, fingerprint, positionMs);
    }

    internal static SampleRequest Poll(string id, StatusReply status, string operation, string fingerprint)
    {
        return new SampleRequest("poll", id, status, operation, fingerprint);
    }

    internal static SampleRequest Block(string id, StatusReply status, SampleReply ready, long offset, int count)
    {
        RequireReady(status, ready);
        if (count < 1 || count > BlockLimit || offset < 0 || offset > ready.Size - count)
            throw new InvalidDataException();
        return new SampleRequest("read", id, status, ready.Operation, ready.Fingerprint,
            ready: ready, offset: offset, count: count);
    }

    internal static SampleRequest Frame(string id, StatusReply status, SampleReply ready, long ticks)
    {
        RequireReady(status, ready);
        if (ticks < 0 || ticks > 2 * (ready.StopTicks - ready.StartTicks))
            throw new InvalidDataException();
        return new SampleRequest("frame", id, status, ready.Operation, ready.Fingerprint,
            ready: ready, ticks: ticks);
    }

    internal static SampleRequest Close(string id, StatusReply status, string operation)
    {
        return new SampleRequest("close", id, status, operation, null);
    }

    static void RequireReady(StatusReply status, SampleReply ready)
    {
        if (status == null || ready == null || !ready.Ok || ready.State != "ready" ||
            ready.ArchiveId != status.ArchiveId || ready.Revision != status.Revision)
            throw new InvalidDataException();
    }

    static bool ValidId(string value)
    {
        return value != null && Regex.IsMatch(value, @"\A[0-9a-f]{32}\z");
    }

    SampleRequest(string command, string id, StatusReply status, string operation, string fingerprint,
                  long? positionMs = null, SampleReply ready = null, long offset = 0, int count = 0, long ticks = 0)
    {
        if (status == null || !status.Ok) throw new InvalidDataException();
        ArchiveId = status.ArchiveId;
        Revision = status.Revision;
        if (!ValidId(id) || !ValidId(ArchiveId) || !ValidId(operation) || (command != "open" && id == operation) ||
            Revision < 0 || Revision > 999999999999L || (command != "close" &&
            (fingerprint == null || !Regex.IsMatch(fingerprint, @"\A[0-9a-f]{64}\z"))))
            throw new InvalidDataException();
        Id = id;
        Command = command;
        Operation = operation;
        Fingerprint = fingerprint;
        Ready = ready;
        Offset = offset;
        Count = count;
        Ticks = ticks;

        string body = "\"operation\":\"" + operation + "\"";
        switch (command)
        {
            case "open":
                body = "\"fingerprint\":\"" + fingerprint + "\",\"positionMs\":" +
                    (positionMs.HasValue ? DesktopProtocol.Integer(positionMs.Value) : "\"end\"");
                break;
            case "read":
                body += ",\"offset\":" + DesktopProtocol.Integer(offset) + ",\"count\":" + DesktopProtocol.Integer(count);
                break;
            case "frame": body += ",\"ticks\":" + DesktopProtocol.Integer(ticks); break;
            case "poll": case "close": break;
            default: throw new InvalidDataException();
        }
        wire = "{\"v\":1,\"op\":\"sample." + command + "\",\"id\":\"" + id +
            "\",\"archive\":\"" + ArchiveId + "\",\"rev\":" + DesktopProtocol.Integer(Revision) +
            ",\"body\":{" + body + "}}\n";
        if (wire.Length > 65537) throw new InvalidDataException();
    }
}

internal sealed class SampleReply
{
    internal readonly bool Ok, Retry;
    internal readonly string ArchiveId, Operation, Fingerprint, State, Error, Hint;
    internal readonly long Revision, Size, StartTicks, StopTicks, FirstPts, Offset, Ticks, Pts;
    internal readonly int Stream, Frames, Count;
    internal readonly byte[] Data;

    internal SampleReply(string error, string hint, bool retry)
    {
        State = "failed";
        Error = error;
        Hint = hint;
        Retry = retry;
    }

    internal SampleReply(SampleRequest request, string state)
    {
        Ok = true;
        ArchiveId = request.ArchiveId;
        Revision = request.Revision;
        Operation = request.Operation;
        State = state;
    }

    internal SampleReply(SampleRequest request, long size, int frames, int stream,
                         long start, long stop, long first) : this(request, "ready")
    {
        // A source frame occupies at least one 1/60000 tick. Both the source
        // origin and the absolute cut must be representable on the original clock.
        long duration = stop - start;
        if (size < 1 || frames < 1 || duration < frames || duration > 600000 ||
            first <= Int64.MinValue + start || first > Int64.MaxValue - duration)
            throw new InvalidDataException();
        Fingerprint = request.Fingerprint;
        Size = size;
        Frames = frames;
        Stream = stream;
        StartTicks = start;
        StopTicks = stop;
        FirstPts = first;
    }

    internal SampleReply(SampleRequest request, byte[] data) : this(request, "block")
    {
        Offset = request.Offset;
        Count = request.Count;
        Data = data;
    }

    internal SampleReply(SampleRequest request, long pts) : this(request, "frame")
    {
        var ready = request.Ready;
        long duration = ready.StopTicks - ready.StartTicks;
        // A held frame may start earlier, never later. Distinct source PTS
        // leave at most one subsequent frame start per remaining whole tick.
        // The last tick and the exact endpoint both select the final frame.
        long at = request.Ticks / 2;
        long remaining = Math.Max(0, duration - at - 1);
        long minimum = Math.Max(0, ready.Frames - 1 - remaining);
        if (pts < ready.FirstPts + minimum || pts >= ready.FirstPts + duration ||
            pts > ready.FirstPts + at ||
            (ready.Frames == 1 && pts != ready.FirstPts))
            throw new InvalidDataException();
        Stream = ready.Stream;
        Fingerprint = request.Fingerprint;
        Ticks = request.Ticks;
        Pts = pts;
    }
}

internal static partial class DesktopProtocol
{
    internal static SampleReply ReadSample(Stream stream, SampleRequest request)
    {
        return new StatusReader(ReadLine(stream)).Sample(request);
    }

    sealed partial class StatusReader
    {
        long SampleTime(bool signed)
        {
            string token = Token(20);
            long value;
            if (!Int64.TryParse(token, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out value) ||
                value == Int64.MinValue || (!signed && value < 0) ||
                token != value.ToString(CultureInfo.InvariantCulture))
                throw new InvalidDataException();
            return value;
        }

        static SampleReply DecodeBlock(SampleRequest request, string token)
        {
            if (token.Length != ((request.Count + 2) / 3) * 4) throw new InvalidDataException();
            byte[] data;
            try { data = Convert.FromBase64String(token); }
            catch (FormatException) { throw new InvalidDataException(); }
            try
            {
                if (data.Length != request.Count || Convert.ToBase64String(data) != token)
                    throw new InvalidDataException();
                return new SampleReply(request, data);
            }
            catch
            {
                Array.Clear(data, 0, data.Length);
                throw;
            }
        }

        // Parse all fields before decoding any sample bytes. The enclosing
        // message can still fail identity, revision or framing checks.
        Func<SampleReply> SampleResult(SampleRequest request)
        {
            string state = "", fingerprint = "", operation = "";
            long start = 0, stop = 0, first = 0, pts = 0, size = 0, offset = 0, ticks = 0;
            int stream = 0, frames = 0, count = 0;
            string data = null;
            var keys = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "state": state = Token(); break;
                    case "operation": operation = Token(); break;
                    case "fingerprint": fingerprint = Token(); break;
                    case "size": size = Number(64 * 1024 * 1024); break;
                    case "frames": frames = (int)Number(1024); break;
                    case "stream": stream = (int)Number(31); break;
                    case "startTicks": start = SampleTime(false); break;
                    case "stopTicks": stop = SampleTime(false); break;
                    case "firstPts": first = SampleTime(true); break;
                    case "offset": offset = Number(64 * 1024 * 1024 - 1); break;
                    case "count": count = (int)Number(SampleRequest.BlockLimit); break;
                    case "data": data = Token(((request.Count + 2) / 3) * 4); break;
                    case "ticks": ticks = Number(1200000); break;
                    case "pts": pts = SampleTime(true); break;
                    default: throw new InvalidDataException();
                }
            });
            if (operation != request.Operation) throw new InvalidDataException();
            string command = request.Command;
            if (keys.SetEquals(new[] { "state", "operation" }) &&
                ((state == "running" && (command == "open" || command == "poll")) ||
                ((state == "closing" || state == "closed") && (command == "close" || command == "poll"))))
                return () => new SampleReply(request, state);
            if (command == "poll" && state == "ready" && fingerprint == request.Fingerprint &&
                keys.SetEquals(new[] { "state", "operation", "fingerprint", "size", "frames", "stream",
                    "startTicks", "stopTicks", "firstPts" }))
                return () => new SampleReply(request, size, frames, stream, start, stop, first);
            if (command == "read" && state == "block" && offset == request.Offset && count == request.Count &&
                keys.SetEquals(new[] { "state", "operation", "offset", "count", "data" }))
                return () => DecodeBlock(request, data);
            if (command == "frame" && state == "frame" && ticks == request.Ticks &&
                fingerprint == request.Fingerprint && stream == request.Ready.Stream &&
                keys.SetEquals(new[] { "state", "operation", "fingerprint", "stream", "ticks", "pts" }))
                return () => new SampleReply(request, pts);
            throw new InvalidDataException();
        }

        static bool SampleError(string code, string hint, bool retry)
        {
            switch (code)
            {
                case "INVALID": return !retry && (hint == "invalid" || hint == "format");
                case "DENIED": return !retry && (hint == "denied" || hint == "expired" || hint == "cancelled");
                case "CONFLICT": return !retry && (hint == "changed" || hint == "conflict");
                case "BUSY": return retry && hint == "busy";
                case "NO_SPACE": return retry && hint == "space";
                case "MISSING": return retry && (hint == "missing" || hint == "origin");
                case "STALE": return retry && hint == "stale";
                case "UNAVAILABLE":
                    return hint == "archive" || (retry && (hint == "timeout" || hint == "tool" || hint == "origin"));
                default: return false;
            }
        }

        internal SampleReply Sample(SampleRequest request)
        {
            bool ok = false, retry = false;
            string code = "", hint = "";
            Func<SampleReply> result = null;
            var top = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "id": if (Token() != request.Id) throw new InvalidDataException(); break;
                    case "ok": ok = Flag(); break;
                    case "rev": if (Number(MaxRevision) != request.Revision) throw new InvalidDataException(); break;
                    case "result": result = SampleResult(request); break;
                    case "error": code = Token(); break;
                    case "hint": hint = Token(); break;
                    case "retry": retry = Flag(); break;
                    default: throw new InvalidDataException();
                }
            });
            WhiteSpace();
            if (pos != wire.Length) throw new InvalidDataException();
            if (ok && top.SetEquals(new[] { "id", "ok", "rev", "result" })) return result();
            if (!ok && top.SetEquals(new[] { "id", "ok", "error", "retry", "hint" }) &&
                SampleError(code, hint, retry))
                return new SampleReply(code, hint, retry);
            throw new InvalidDataException();
        }
    }
}
