using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

internal sealed class SampleAction
{
    internal readonly string Kind;
    internal readonly int Sequence, Parent;
    internal readonly long? Value;

    SampleAction(string kind, int sequence, int parent, long? value)
    {
        Kind = kind;
        Sequence = sequence;
        Parent = parent;
        Value = value;
    }

    static bool Number(string field, long limit, out long number)
    {
        return Int64.TryParse(field, NumberStyles.None, CultureInfo.InvariantCulture, out number) &&
               number >= 0 && number <= limit && number.ToString(CultureInfo.InvariantCulture) == field;
    }

    internal static SampleAction Parse(string text)
    {
        if (text == null || text.Length > 64) return null;
        string[] parts = text.Split(':');
        long seq, parent, value;
        if (parts.Length < 2 || !Number(parts[1], Int32.MaxValue, out seq) || seq == 0) return null;
        if (parts.Length == 2 && (parts[0] == "library.release" || parts[0] == "library.dismiss"))
            return new SampleAction(parts[0], (int)seq, 0, null);
        if (parts.Length != 4 || !Number(parts[2], Int32.MaxValue, out parent) || parent == 0) return null;
        if (parts[0] == "library.frame" && Number(parts[3], 1200000, out value))
            return new SampleAction(parts[0], (int)seq, (int)parent, value);
        if (parts[0] != "library.sample" || parent >= seq) return null;
        if (parts[3] == "end") return new SampleAction(parts[0], (int)seq, (int)parent, null);
        return Number(parts[3], 9007199254740991L, out value)
            ? new SampleAction(parts[0], (int)seq, (int)parent, value) : null;
    }
}

// The UI owns state transitions and WebView2 callbacks. Only this pump uses
// the pipe during playback. All blocking work is scheduled on the thread pool.
internal sealed class SamplePlayback
{
    sealed class Rejected : Exception
    {
        internal readonly string Hint;
        internal Rejected(string hint) { Hint = hint; }
    }

    sealed class Delivery
    {
        internal SampleRange Range;
        internal Action<SampleRange,SampleResource> Respond;

        internal void Finish(SampleResource stream)
        {
            var once = Respond;
            Respond = null;
            if (once != null) once(stream == null ? null : Range, stream);
            else if (stream != null) stream.Revoke();
        }
    }

    readonly SampleAction opening;
    readonly StatusReply status;
    readonly string fingerprint, operation = Id();
    readonly long streamIndex;
    readonly Func<SampleRequest,SampleReply> exchange;
    readonly Func<long> clock;
    readonly Func<bool> active;
    readonly Action<string> send;
    readonly Action complete, broken;
    readonly Queue<Delivery> queue = new Queue<Delivery>();
    readonly List<SampleResource> streams = new List<SampleResource>();
    Delivery delivering;
    SampleAction pending;
    SampleReply ready, firstFrame;
    bool delivered;
    TaskCompletionSource<SampleReply> reviewClose;
    int lastSerial;
    long busyUntil, prepareUntil, closeUntil, expires, idle, nextCheck;
    volatile bool stopped;
    bool opened, finished;
    string reason;
    internal string Uri { get; private set; }
    internal int Sequence { get { return opening.Sequence; } }
    internal int Inspection { get { return opening.Parent; } }

    internal SamplePlayback(SampleAction opening, StatusReply archive, string fingerprint, long stream,
        Func<SampleRequest,SampleReply> exchange, Func<long> clock, Func<bool> active,
        Action<string> send, Action complete, Action broken)
    {
        this.opening = opening;
        // A refresh must never retarget a pending reply, even on failure.
        status = new StatusReply { Ok = archive.Ok, ArchiveId = archive.ArchiveId, Revision = archive.Revision };
        this.fingerprint = fingerprint;
        streamIndex = stream;
        this.exchange = exchange;
        this.clock = clock;
        this.active = active;
        this.send = send;
        this.complete = complete;
        this.broken = broken;
    }

    static string Id() { return Guid.NewGuid().ToString("N"); }
    static string N(long value) { return value.ToString(CultureInfo.InvariantCulture); }

    internal static string Message(int seq, string state, string fields)
    {
        return "{\"type\":\"sample\",\"seq\":" + N(seq) + ",\"state\":\"" + state + "\"" + fields + "}";
    }

    void Notice(string state, string fields = "")
    {
        if (active()) send(Message(Sequence, state, fields));
    }

    // Used on WebView stream threads as well as the UI and pipe worker.
    bool ValidAt(long now)
    {
        return !stopped && now < Interlocked.Read(ref expires) && now < Interlocked.Read(ref idle);
    }

    bool Valid() { return ValidAt(clock()); }

    internal bool Available { get { return ready != null && Valid() && active(); } }

    // Called on the playback thread before revocation. A regular close never
    // creates a review. Resolve only after the original pump has surrendered
    // the pipe, including any final closing -> poll -> closed exchange.
    internal Task<SampleReply> CloseForReview(int sequence, int inspection,
        Action<SampleReply,SampleReply> capture)
    {
        if (Sequence != sequence || Inspection != inspection || !Available || !delivered ||
            firstFrame == null || reviewClose != null || finished) throw new InvalidOperationException();
        capture(ready, firstFrame);
        reviewClose = new TaskCompletionSource<SampleReply>();
        Cancel(null);
        return reviewClose.Task;
    }

    internal void Cancel(string hint)
    {
        if (stopped)
        {
            // A previously started frame lookup or lease check may fail
            // after local revocation. Still drain close, but never validate it.
            if (reviewClose != null && hint != null && reason == null)
            {
                reason = hint;
                try { Notice("failed", ",\"hint\":\"" + reason + "\""); }
                catch (Exception) { Abort(); }
            }
            return;
        }
        stopped = true;
        reason = hint;
        closeUntil = clock() + 18000;
        Uri = null;
        pending = null;
        // A disconnected renderer must not prevent release of any other
        // response. Never invoke broken until the pending queue is drained.
        bool failed = false;
        try { if (reason != null) Notice("failed", ",\"hint\":\"" + reason + "\""); }
        catch (Exception) { failed = true; }
        foreach (var stream in streams) stream.Revoke();
        streams.Clear();
        try { if (delivering != null) delivering.Finish(null); }
        catch (Exception) { failed = true; }
        while (queue.Count != 0)
        {
            try { queue.Dequeue().Finish(null); }
            catch (Exception) { failed = true; }
        }
        if (failed) Abort();
    }

    void Abort()
    {
        if (finished) return;
        finished = true;
        if (reviewClose != null) reviewClose.TrySetCanceled();
        broken();
    }

    internal void Tick()
    {
        if (finished) return;
        long now = clock(), limit = Interlocked.Read(ref busyUntil);
        if ((limit != 0 && now >= limit) || (stopped && now >= closeUntil))
        {
            Cancel("timeout");
            Abort();
        }
        else if (stopped) return; // Local revocation is not a failed lease check.
        else if (!active()) Cancel(null);
        else if (ready == null && now >= prepareUntil) Cancel("timeout");
        else if (ready != null && !Valid()) Cancel("expired");
    }

    internal void Frame(SampleAction action)
    {
        if (stopped || action.Kind != "library.frame" || action.Sequence != Sequence || ready == null || !active() ||
            action.Parent <= lastSerial || action.Value.Value > 2 * (ready.StopTicks - ready.StartTicks)) return;
        long now = clock();
        if (!ValidAt(now)) { Cancel("expired"); return; }
        lastSerial = action.Parent;
        pending = action;
        Interlocked.Exchange(ref idle, now + 30000);
    }

    internal void Request(string[] headers, Action<SampleRange,SampleResource> respond)
    {
        if (!Available) { respond(null, null); return; }
        var range = SampleRange.Parse(headers, ready.Size);
        if (range.Status == 416) { respond(range, null); return; }
        if (queue.Count >= 2) { respond(null, null); return; }
        queue.Enqueue(new Delivery { Range = range, Respond = respond });
    }

    // Only called off the UI thread. The bound also covers each block in a
    // long transfer. A failed pipe cannot be reused for a different request.
    SampleReply Call(SampleRequest request)
    {
        long until = clock() + 16000;
        Interlocked.Exchange(ref busyUntil, until);
        SampleReply reply = null;
        try
        {
            reply = exchange(request);
            if (clock() >= until) throw new IOException();
            if (!reply.Ok) throw new Rejected(reply.Hint);
            return reply;
        }
        catch
        {
            // Load takes ownership only when the fetch completes. A late
            // response can already contain a full block at this point.
            if (reply != null && reply.Data != null)
                Array.Clear(reply.Data, 0, reply.Data.Length);
            throw;
        }
        finally { Interlocked.Exchange(ref busyUntil, 0); }
    }

    SampleReply Poll()
    {
        return Call(SampleRequest.Poll(Id(), status, operation, fingerprint));
    }

    void Recheck()
    {
        var r = Poll();
        if (r.State != "ready") throw new Rejected("expired");
        if (r.Size != ready.Size || r.Frames != ready.Frames || r.Stream != ready.Stream ||
            r.FirstPts != ready.FirstPts || r.StartTicks != ready.StartTicks || r.StopTicks != ready.StopTicks)
            throw new InvalidDataException();
    }

    async Task Prepare()
    {
        Notice("preparing");
        var first = await Task.Run(() =>
            Call(SampleRequest.Open(operation, status, fingerprint, opening.Value)));
        opened = true;
        if (first.State != "running") throw new InvalidDataException();
        while (!stopped)
        {
            var r = await Task.Run((Func<SampleReply>)Poll);
            if (stopped) return;
            if (clock() >= prepareUntil) throw new Rejected("timeout");
            if (r.State == "running") { await Task.Delay(60); continue; }
            if (r.State != "ready") throw new Rejected("expired");
            if (r.Stream != streamIndex || r.Size > 64 * 1024 * 1024) throw new Rejected("format");
            long now = clock();
            expires = now + 120000;
            idle = now + 30000;
            nextCheck = now + 1000;
            ready = r;
            Uri = DesktopProtocol.Origin + "sample/" + Id() + ".mp4";
            Notice("ready", ",\"url\":\"" + Uri + "\",\"startTicks\":\"" + N(r.StartTicks) +
                "\",\"stopTicks\":\"" + N(r.StopTicks) + "\",\"firstPts\":\"" + N(r.FirstPts) +
                "\",\"stream\":" + N(r.Stream) + ",\"frames\":" + N(r.Frames));
            return;
        }
    }

    SampleResource Assemble(SampleRange range)
    {
        var body = SampleResource.Load(range, (offset, count) =>
            Call(SampleRequest.Block(Id(), status, ready, offset, count)).Data, Valid);
        try
        {
            Recheck();
            if (!Valid()) throw new OperationCanceledException();
            return body;
        }
        catch { body.Revoke(); throw; }
    }

    async Task Deliver()
    {
        delivering = queue.Dequeue();
        // Keep at most two live response streams. A later seek supersedes
        // prior transfers; never retain a growing history of browser reads.
        streams.RemoveAll(stream => !stream.CanRead);
        while (streams.Count >= 2)
        {
            streams[0].Revoke();
            streams.RemoveAt(0);
        }
        var range = delivering.Range;
        var body = await Task.Run(() => Assemble(range));
        // Retain ownership before any UI callback can throw. An earlier
        // cancellation has already drained the collection, so discard directly.
        if (stopped) { body.Revoke(); return; }
        streams.Add(body);
        if (!Available) { Cancel("expired"); return; }
        nextCheck = clock() + 1000;
        delivering.Finish(body);
        delivered = true;
        delivering = null;
    }

    async Task Locate()
    {
        var intent = pending;
        pending = null;
        var r = await Task.Run(() => Call(SampleRequest.Frame(Id(), status, ready, intent.Value.Value)));
        if (!Available || lastSerial != intent.Parent) return;
        if (r.Ticks == 0 && r.Pts == ready.FirstPts) firstFrame = r;
        Notice("frame", ",\"serial\":" + N(intent.Parent) + ",\"ticks\":" + N(r.Ticks) +
            ",\"stream\":" + N(r.Stream) + ",\"pts\":\"" + N(r.Pts) + "\"");
    }

    async Task<SampleReply> Release()
    {
        var response = await Task.Run(() => Call(SampleRequest.Close(Id(), status, operation)));
        while (response.State == "closing" && !finished)
        {
            if (clock() >= closeUntil) throw new IOException();
            await Task.Delay(35);
            response = await Task.Run((Func<SampleReply>)Poll);
        }
        if (response.State != "closed" || clock() >= closeUntil) throw new InvalidDataException();
        return response;
    }

    internal async void Start()
    {
        prepareUntil = clock() + 120000;
        try
        {
            try
            {
                await Prepare();
                while (!stopped)
                {
                    if (!Available) { Cancel("expired"); break; }
                    if (clock() >= nextCheck)
                    {
                        await Task.Run((Action)Recheck);
                        nextCheck = clock() + 1000;
                    }
                    if (stopped) break;
                    if (queue.Count != 0) await Deliver();
                    if (!stopped && pending != null) await Locate();
                    if (!stopped && pending == null && queue.Count == 0) await Task.Delay(25);
                }
            }
            catch (Rejected error) { Cancel(error.Hint); }
            catch (OperationCanceledException)
            {
                // Local revocation deliberately makes range assembly abort.
                // A core rejection instead arrives through Rejected above.
                if (!stopped) Cancel("expired");
            }
            if (finished) return;
            var closed = opened ? await Release() : null;
            if (finished) return;
            if (reason == null) Notice("closed");
            complete();
            if (reviewClose != null)
            {
                if (closed != null && reason == null && active()) reviewClose.TrySetResult(closed);
                else reviewClose.TrySetCanceled();
            }
            finished = true;
        }
        catch (Exception)
        {
            if (finished) return;
            Cancel("archive");
            Abort();
        }
    }
}
