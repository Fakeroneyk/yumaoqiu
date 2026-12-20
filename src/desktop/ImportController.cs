using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;

// All state changes are on the WinForms thread. The core owns the long-running
// worker. Only one bounded pipe exchange is outstanding at a time.
internal sealed partial class ImportController
{
    readonly Func<string, string, StatusReply, string, LibraryReply> exchange;
    readonly Func<string> select;
    readonly Func<bool> active;
    readonly Action<string> send;
    readonly Action<bool> deadline;
    readonly Action channelFailed;
    StatusReply archive;
    bool transferring, cancel, listed, pagePending, catalogPending;
    long seq;
    int offset;
    string ticket;
    int catalogSequence, boundSequence, sampleSequence;
    internal Action<int, int> CameraBound { private get; set; }
    LibraryReply boundPage;
    int sourceRunning, inspectionRunning;
    SourceGrant location;
    SourceCommand inspected;
    long inspectedStream;

    internal void DismissInspection(int sequence)
    {
        if (inspected != null && (sequence == 0 || inspected.Sequence == sequence))
            inspected = null;
        if (sequence != 0 && inspectionRunning == sequence) cancel = true;
    }

    // While a sample closes, only one subsequent page operation can wait.
    // Cancellation targets that exact operation and must not close a newer sample.
    internal bool DeferDuringPlayback(string message, ref string waiting)
    {
        var source = DesktopProtocol.SourceAction(message);
        var catalog = DesktopProtocol.CatalogAction(message);
        var history = DesktopProtocol.HistoryAction(message);
        if (source != null && source.Operation == "stop")
        {
            var queued = DesktopProtocol.SourceAction(waiting);
            if (queued != null && queued.Sequence == source.Sequence)
            {
                waiting = null;
                catalogSequence = Math.Max(catalogSequence, queued.Sequence);
                SourceNotice(queued, "cancelled");
            }
            return false;
        }
        if (message == "library.cancel")
        {
            if (waiting == "library.pick") waiting = null;
            return false;
        }
        if (waiting != null) return false;
        if (source != null)
        {
            if (source.Sequence <= catalogSequence || source.Operation == "relink" ||
                source.ParentSequence != boundSequence || boundPage == null ||
                source.Index >= boundPage.Rows.Count) return false;
        }
        else if (catalog != null)
        {
            if (catalog.Sequence <= catalogSequence) return false;
        }
        else if (history != null)
        {
            if (history.Sequence <= catalogSequence || history.Operation != "history" ||
                !HistoryTarget(history)) return false;
        }
        else if (message != "library.pick" && message != "library.next" && message != "library.prev")
            return false;
        waiting = message;
        DismissInspection(0);
        return true;
    }

    // The page can name a successful inspection, never a media identity.
    internal bool TryPlayback(int sequence, int inspection, out string fingerprint, out long stream, bool blocked = false)
    {
        fingerprint = null;
        stream = -1;
        // A busy reply consumes this sample request without consuming a pending
        // catalog operation that must still run when the previous sample closes.
        if (sequence <= sampleSequence || sequence <= catalogSequence) return false;
        sampleSequence = sequence;
        if (blocked || !active() || !listed || Busy) return false;
        catalogSequence = sequence;
        if (inspected == null || inspected.Sequence != inspection || boundPage == null ||
            inspected.ParentSequence != boundSequence || boundPage.Revision != archive.Revision ||
            inspected.Index >= boundPage.Rows.Count) return false;
        DismissHistory();
        fingerprint = boundPage.Rows[inspected.Index].Fingerprint;
        stream = inspectedStream;
        return true;
    }

    // A re-link grant is tied to one row of a specific displayed find page.
    // Only native code holds the ID that the core will accept as a selection.
    sealed class SourceGrant
    {
        internal int Sequence;
        internal string Ticket;
        internal LibraryRow Target;
    }

    internal ImportController(Func<string, string, StatusReply, string, LibraryReply> exchange,
        Func<string> select, Func<bool> active, Action<string> send, Action<bool> deadline,
        Action channelFailed, Func<StatusReply, string, HistoryClip, int, HistoryPage> readHistory = null)
    {
        this.readHistory = readHistory;
        this.exchange = exchange;
        this.select = select;
        this.active = active;
        this.send = send;
        this.deadline = deadline;
        this.channelFailed = channelFailed;
    }

    internal bool Listing { get { return pagePending || catalogPending; } }
    internal bool Busy { get { return transferring || ticket != null || location != null; } }
    internal bool SourceRunning { get { return sourceRunning != 0; } }
    bool SourceBusy { get { return SourceRunning || location != null; } }

    static string NewId() { return Guid.NewGuid().ToString("N"); }
    static string N(long value) { return DesktopProtocol.Integer(value); }

    async Task<LibraryReply> Call(string op, string id, string body)
    {
        deadline(true);
        try
        {
            var reply = await Task.Run(() => exchange(op, id, archive, body));
            if (!active()) throw new OperationCanceledException();
            return reply;
        }
        finally { deadline(false); }
    }

    internal static string Notification(long sequence, LibraryReply r)
    {
        return "{\"type\":\"import\",\"seq\":" + N(sequence) + ",\"state\":\"" + r.State +
            "\",\"name\":" + DesktopProtocol.FilenameJson(r.Name) + ",\"size\":" + N(r.Size) +
            ",\"free\":" + N(r.Free) + ",\"copyBytes\":" + N(r.State == "selected" ? r.CopyBytes : 0) +
            ",\"mode\":\"" + r.Mode + "\",\"phase\":\"" + r.Phase +
            "\",\"done\":" + N(r.Done) + ",\"total\":" + N(r.Total) + ",\"hint\":\"" + r.Hint + "\"}";
    }

    void Notify(LibraryReply r)
    {
        if (active()) send(Notification(++seq, r));
    }

    async Task Page(int next)
    {
        boundPage = null;
        // List delivery is recoverable. Drain the same pipe before a queued
        // refresh, keeping the archive lease and ignoring the late page.
        string body = "{\"offset\":" + N(next) + "}";
        LibraryReply r;
        pagePending = true;
        try
        {
            var query = Task.Run(() => exchange("query", NewId(), archive, body));
            if (await Task.WhenAny(query, Task.Delay(14500)) != query)
            {
                listed = false;
                Notify(new LibraryReply { State = "failed", Hint = "timeout" });
                await query;
                return;
            }
            r = await query;
            if (!active()) return;
        }
        finally { pagePending = false; }
        if (r.State == "failed") { Notify(r); return; }
        if (r.Count != archive.RecordingCount || r.Revision != archive.Revision || next != r.Offset)
            throw new InvalidDataException();
        var page = new StringBuilder("{\"type\":\"library\",\"rev\":" + N(r.Revision) +
            ",\"offset\":" + N(next) + ",\"recordings\":" + N(r.Count) + ",\"rows\":[");
        listed = true;
        offset = next;
        send(RowsJson(page, r, false));
    }

    static string RowsJson(StringBuilder page, LibraryReply r, bool catalog)
    {
        bool first = true;
        foreach (var row in r.Rows)
        {
            if (!first) page.Append(',');
            first = false;
            page.Append("{\"name\":").Append(DesktopProtocol.FilenameJson(row.Name))
                .Append(",\"mode\":\"").Append(row.Mode).Append("\",\"size\":").Append(N(row.Size))
                .Append(",\"fingerprint\":\"").Append(row.Fingerprint).Append('"');
            if (catalog)
                page.Append(",\"version\":").Append(N(row.Version))
                    .Append(",\"labels\":").Append(row.Labels.Json(false))
                    .Append(",\"prior\":").Append(row.Prior == null ? "null" : row.Prior.Json(false));
            page.Append('}');
        }
        return page.Append("]}").ToString();
    }

    internal void Open(StatusReply status)
    {
        if (Busy || !status.Ok || !active()) return;
        archive = status;
        listed = false;
        Dispatch("open");
    }

    internal void Handle(string action)
    {
        if (!active()) return;
        var history = DesktopProtocol.HistoryAction(action);
        if (history != null)
        {
            if (history.Sequence <= catalogSequence) return;
            catalogSequence = history.Sequence;
            if (Busy || !listed)
            {
                DismissHistory();
                HistoryFailure(history, "busy");
            }
            else Dispatch(action, history: history);
            return;
        }
        var source = DesktopProtocol.SourceAction(action);
        if (source != null)
        {
            if (source.Operation == "stop")
            {
                // Stop reuses the target sequence even when a busy reply has
                // advanced the page's high-water mark. No second pipe reader.
                if (source.Sequence == sourceRunning) cancel = true;
                else if (!transferring && location != null && source.Sequence == location.Sequence)
                    Dispatch(action, null, source);
                return;
            }
            if (source.Sequence <= catalogSequence) return;
            catalogSequence = source.Sequence;
            if (!listed || transferring || ticket != null || (location != null && source.Operation != "relink"))
                SourceFailure(source, "busy");
            else Dispatch(action, null, source);
            return;
        }
        var command = DesktopProtocol.CatalogAction(action);
        if (command != null)
        {
            // Sequences are scoped to this page, not to an archive refresh.
            if (command.Sequence <= catalogSequence) return;
            catalogSequence = command.Sequence;
            if (Busy || !listed) CatalogFailure(command, "busy");
            else Dispatch(action, command);
            return;
        }
        if (!listed || !DesktopProtocol.LibraryAction(action)) return;
        if (transferring || SourceBusy)
        {
            if (action == "library.cancel" && !SourceBusy) cancel = true;
            // A timeout can return the UI to the previous list before the
            // pipe drains. Unblock its picker or paging state immediately.
            else if ((catalogPending || SourceBusy) &&
                (action == "library.pick" || action == "library.prev" || action == "library.next"))
                Notify(new LibraryReply { State = "failed", Hint = "busy" });
            return;
        }
        if (ticket == null)
        {
            if (action == "library.next" && (long)offset + 20 < archive.RecordingCount ||
                action == "library.prev" && offset >= 20 ||
                action == "library.pick" && !archive.ReadOnly) Dispatch(action);
            return;
        }
        if (action == "library.cancel" || action == "library.import:managed" ||
            action == "library.import:reference") Dispatch(action);
    }

    async void Dispatch(string action, CatalogCommand command = null, SourceCommand source = null,
        HistoryCommand history = null)
    {
        if (history == null) DismissHistory();
        inspected = null;
        transferring = true;
        cancel = false;
        sourceRunning = source == null ? 0 : source.Sequence;
        inspectionRunning = source != null && source.Operation == "inspect" ? source.Sequence : 0;
        try
        {
            if (history != null) await History(history);
            else if (source != null) await Source(source);
            else if (command != null) await Catalog(command);
            else if (action == "open") await Page(0);
            else if (action == "library.prev") await Page(offset-20);
            else if (action == "library.next") await Page(offset+20);
            else if (action == "library.pick") await Pick();
            else await Import(action);
        }
        catch (OperationCanceledException) { if (active()) channelFailed(); }
        catch (Exception) { channelFailed(); }
        finally { transferring = false; sourceRunning = inspectionRunning = 0; }
    }

    static string CatalogHeader(CatalogCommand command, string state)
    {
        return "{\"type\":\"catalog\",\"seq\":" + N(command.Sequence) + ",\"state\":\"" + state + "\"";
    }

    void CatalogFailure(CatalogCommand command, string hint)
    {
        if (active()) send(CatalogHeader(command, "failed") + ",\"hint\":\"" + hint + "\"}");
    }

    async Task Catalog(CatalogCommand command)
    {
        LibraryRow target = null;
        string body;
        if (command.Write)
        {
            if (archive.ReadOnly) { CatalogFailure(command, "denied"); return; }
            // A version of zero is shared by every unlabelled recording.
            // Bind to the page that the user actually saw, not just to an index.
            if (boundPage == null || boundSequence != command.FindSequence ||
                archive.Revision != boundPage.Revision || command.Index >= boundPage.Rows.Count ||
                boundPage.Rows[command.Index].Version != command.Version)
            {
                CatalogFailure(command, "stale");
                return;
            }
            target = boundPage.Rows[command.Index];
            if (target.Labels.Same(command.Labels)) { CatalogFailure(command, "invalid"); return; }
            body = "{\"fingerprint\":\"" + target.Fingerprint + "\",\"version\":" + N(target.Version) +
                   ",\"labels\":" + command.Labels.Json(true) + "}";
        }
        else body = "{\"offset\":" + N(command.Offset) + ",\"filters\":" + command.Labels.Json(true) + "}";
        // Consume the old page before taking a new snapshot or sending a
        // write. Even after a failed write the user must check a fresh page.
        boundPage = null;
        LibraryReply r;
        catalogPending = true;
        try
        {
            var request = Task.Run(() => exchange(command.Write ? "annotate" : "find", NewId(), archive, body));
            if (await Task.WhenAny(request, Task.Delay(14500)) != request)
            {
                // Only drain this operation. A timed-out edit may have committed;
                // require a fresh page and never retry under another operation ID.
                CatalogFailure(command, "timeout");
                await request;
                return;
            }
            r = await request;
            if (!active()) return;
        }
        finally { catalogPending = false; }
        if (r.State == "failed")
        {
            CatalogFailure(command, r.Hint);
            return;
        }
        if (r.Count != archive.RecordingCount) throw new InvalidDataException();
        if (command.Write)
        {
            if (r.Revision != archive.Revision + 1 || r.Version != r.Revision || r.Fingerprint != target.Fingerprint)
                throw new InvalidDataException();
            archive.Revision = r.Revision;
            send(CatalogHeader(command, "saved") + ",\"rev\":" + N(r.Revision) + ",\"recordings\":" + N(r.Count) +
                 ",\"fingerprint\":\"" + r.Fingerprint + "\",\"version\":" + N(r.Version) + "}");
        }
        else
        {
            if (r.Revision != archive.Revision || r.Offset != command.Offset || (command.Labels.Empty && r.Matched != r.Count))
                throw new InvalidDataException();
            boundPage = r;
            boundSequence = command.Sequence;
            if (CameraBound != null) CameraBound(boundSequence, boundPage.Rows.Count);
            var page = new StringBuilder(CatalogHeader(command, "found") + ",\"rev\":" + N(r.Revision) +
                ",\"recordings\":" + N(r.Count) + ",\"matched\":" + N(r.Matched) +
                ",\"offset\":" + N(r.Offset) + ",\"rows\":[");
            send(RowsJson(page, r, true));
        }
    }

    void SourceNotice(SourceCommand command, string state, string fields = "")
    {
        if (active()) send("{\"type\":\"source\",\"seq\":" + N(command.Sequence) +
            ",\"state\":\"" + state + "\"" + fields + "}");
    }

    void SourceFailure(SourceCommand command, string hint)
    {
        // Progress and cancellation replies are shared with imports, including Revoke.
        if (hint == "unverified") throw new InvalidDataException();
        SourceNotice(command, "failed", ",\"hint\":\"" + hint + "\"");
    }

    async Task Revoke(SourceCommand command, string selection)
    {
        var r = await Call("cancel", NewId(), "{\"operation\":\"" + selection + "\"}");
        if (r.State == "failed") { SourceFailure(command, r.Hint); return; }
        if (r.State != "cancelled" || r.Revision != archive.Revision) throw new InvalidDataException();
        SourceNotice(command, "cancelled");
    }

    async Task Locate(SourceCommand command, LibraryRow target)
    {
        await Task.Yield();
        if (!active()) return;
        if (cancel) { SourceNotice(command, "cancelled"); return; }
        string file;
        try { file = select(); }
        catch (Exception) { SourceFailure(command, "denied"); return; }
        if (!active()) return;
        if (file == null || cancel) { SourceNotice(command, "cancelled"); return; }

        string body;
        try { body = DesktopProtocol.SelectionBody(file, target.Fingerprint); }
        catch (InvalidDataException) { SourceFailure(command, "invalid"); return; }
        string id = NewId();
        var r = await Call("locate", id, body);
        if (r.State == "failed") { SourceFailure(command, r.Hint); return; }
        if (r.Revision != archive.Revision || r.Size != target.Size || r.CopyBytes != 0 ||
            r.Name != file.Substring(file.LastIndexOf('\\') + 1)) throw new InvalidDataException();
        if (cancel) { await Revoke(command, id); return; }
        location = new SourceGrant { Sequence = command.Sequence, Ticket = id, Target = target };
        SourceNotice(command, "selected", ",\"name\":" + DesktopProtocol.FilenameJson(r.Name) +
            ",\"size\":" + N(r.Size) + ",\"fingerprint\":\"" + target.Fingerprint + "\"");
    }

    async Task Source(SourceCommand command)
    {
        LibraryRow target;
        string body;
        bool write = command.Operation == "relink";
        bool inspect = command.Operation == "inspect";
        if (write || command.Operation == "stop")
        {
            int selected = write ? command.ParentSequence : command.Sequence;
            if (location == null || selected != location.Sequence) { SourceFailure(command, "stale"); return; }
            var grant = location;
            location = null;
            if (!write) { await Revoke(command, grant.Ticket); return; }
            if (archive.ReadOnly) { SourceFailure(command, "denied"); return; }
            if (boundPage == null || boundPage.Revision != archive.Revision)
            {
                SourceFailure(command, "stale");
                return;
            }
            target = grant.Target;
            body = "{\"selection\":\"" + grant.Ticket + "\",\"fingerprint\":\"" + target.Fingerprint + "\"}";
        }
        else
        {
            if (boundPage == null || command.ParentSequence != boundSequence ||
                boundPage.Revision != archive.Revision || command.Index >= boundPage.Rows.Count)
            {
                SourceFailure(command, "stale");
                return;
            }
            target = boundPage.Rows[command.Index];
            if ((!inspect && target.Mode != "reference") || (command.Operation == "locate" && archive.ReadOnly))
            {
                SourceFailure(command, "denied");
                return;
            }
            if (command.Operation == "locate") { await Locate(command, target); return; }
            body = "{\"fingerprint\":\"" + target.Fingerprint + "\"}";
        }

        string id = NewId();
        var r = await Call(command.Operation, id, body);
        r = await MonitorJob(id, r, command, target);
        if (r.State == "failed")
        {
            if (inspect && r.Hint == "stale") boundPage = null;
            SourceFailure(command, r.Hint);
            return;
        }
        if (r.State == "cancelled")
        {
            if (r.Revision != archive.Revision) throw new InvalidDataException();
            SourceNotice(command, "cancelled");
            return;
        }
        string expected = inspect ? "inspected" : write ? "relinked" : "verified";
        if (r.State != expected || r.Mode != target.Mode ||
            r.Fingerprint != target.Fingerprint || r.Count != archive.RecordingCount ||
            r.Revision != archive.Revision + (write ? 1 : 0)) throw new InvalidDataException();
        // A read has no durable outcome to report after the user stopped it.
        // Still validate the late terminal reply before releasing the pipe.
        if (inspect && cancel) { SourceNotice(command, "cancelled"); return; }
        if (write)
        {
            archive.Revision = r.Revision;
            boundPage = null;
        }
        if (inspect)
        {
            inspected = command;
            inspectedStream = r.Stream;
        }
        SourceNotice(command, r.State, ",\"fingerprint\":\"" + r.Fingerprint + "\",\"rev\":" +
            N(r.Revision) + ",\"recordings\":" + N(r.Count) + (inspect ? InspectionFields(r) : ""));
    }

    static string InspectionFields(LibraryReply r)
    {
        return ",\"mode\":\"" + r.Mode + "\",\"codec\":\"" + r.Codec + "\",\"width\":" + N(r.Width) +
            ",\"height\":" + N(r.Height) + ",\"rotation\":\"" + r.Rotation + "\",\"frames\":" + N(r.Frames) +
            ",\"stream\":" + N(r.Stream) + ",\"durationMs\":" + N(r.DurationMs);
    }

    async Task<LibraryReply> MonitorJob(string id, LibraryReply r, SourceCommand source = null, LibraryRow target = null)
    {
        bool requested = false;
        while (r.State == "running")
        {
            if (r.Revision != archive.Revision) throw new InvalidDataException();
            if (source == null) Notify(r);
            else
            {
                if (!DesktopProtocol.SourceProgress(r, source.Operation) ||
                    (r.Phase == "hash" && r.Total != target.Size)) throw new InvalidDataException();
                SourceNotice(source, "running", ",\"phase\":\"" + r.Phase + "\",\"done\":" +
                    N(r.Done) + ",\"total\":" + N(r.Total));
            }
            await Task.Delay(120);
            if (!active()) throw new OperationCanceledException();
            bool stopping = !requested && cancel;
            requested |= stopping;
            r = await Call(stopping ? "cancel" : "progress", NewId(), "{\"operation\":\"" + id + "\"}");
        }
        if (r.Hint == "origin" && (source == null || target.Mode != "reference" ||
            (source.Operation != "verify" && source.Operation != "inspect"))) throw new InvalidDataException();
        return r;
    }

    async Task Pick()
    {
        boundPage = null;
        // Return from WebMessageReceived before entering the native modal loop.
        await Task.Yield();
        if (!active()) return;
        string file;
        try { file = select(); }
        catch (Exception)
        {
            Notify(new LibraryReply { State = "failed", Hint = "denied" });
            return;
        }
        if (!active()) return;
        if (file == null || cancel)
        {
            Notify(new LibraryReply { State = "cancelled" });
            return;
        }
        string body;
        try { body = DesktopProtocol.SelectionBody(file); }
        catch (InvalidDataException)
        {
            Notify(new LibraryReply { State = "failed", Hint = "invalid" });
            return;
        }
        string id = NewId();
        var selected = await Call("prepare", id, body);
        if (selected.State != "failed")
        {
            if (selected.Revision != archive.Revision) throw new InvalidDataException();
            ticket = id;
            if (cancel) { await Import("library.cancel"); return; }
            selected.State = "selected";
            selected.Mode = "managed";
        }
        Notify(selected);
    }

    async Task Import(string action)
    {
        string selection = ticket;
        ticket = null;
        if (action == "library.cancel")
        {
            var stopped = await Call("cancel", NewId(), "{\"operation\":\"" + selection + "\"}");
            if (stopped.State != "failed" && stopped.State != "cancelled") throw new InvalidDataException();
            Notify(stopped);
            return;
        }
        string id = NewId();
        string mode = action == "library.import:managed" ? "managed" : "reference";
        var r = await Call("import", id, "{\"selection\":\"" + selection +
                           "\",\"mode\":\"" + mode + "\",\"player\":null}");
        r = await MonitorJob(id, r);
        if (r.State == "failed" || r.State == "cancelled") { Notify(r); return; }
        bool added = r.State == "added";
        if ((!added && r.State != "duplicate") || r.Revision < archive.Revision ||
            (added && r.Revision == archive.Revision) || r.Count != (long)archive.RecordingCount + (added ? 1 : 0))
            throw new InvalidDataException();
        archive.Revision = r.Revision;
        archive.RecordingCount = r.Count;
        listed = false;
        Notify(r);
        await Page(0);
    }
}
