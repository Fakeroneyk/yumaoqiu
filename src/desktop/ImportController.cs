using System;
using System.IO;
using System.Text;
using System.Threading.Tasks;

// All state changes are on the WinForms thread. The core owns the long-running
// worker. Only one bounded pipe exchange is outstanding at a time.
internal sealed class ImportController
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
    int catalogSequence, boundSequence;
    LibraryReply boundPage;

    internal ImportController(Func<string, string, StatusReply, string, LibraryReply> exchange,
        Func<string> select, Func<bool> active, Action<string> send, Action<bool> deadline,
        Action channelFailed)
    {
        this.exchange = exchange;
        this.select = select;
        this.active = active;
        this.send = send;
        this.deadline = deadline;
        this.channelFailed = channelFailed;
    }

    internal bool Listing { get { return pagePending || catalogPending; } }
    internal bool Busy { get { return transferring || ticket != null; } }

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
        if (transferring)
        {
            if (action == "library.cancel") cancel = true;
            // A catalog timeout can return the UI to the previous list before
            // the pipe drains. Unblock its picker or paging state immediately.
            else if (catalogPending && (action == "library.pick" || action == "library.prev" || action == "library.next"))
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

    async void Dispatch(string action, CatalogCommand command = null)
    {
        transferring = true;
        cancel = false;
        try
        {
            if (command != null) await Catalog(command);
            else if (action == "open") await Page(0);
            else if (action == "library.prev") await Page(offset-20);
            else if (action == "library.next") await Page(offset+20);
            else if (action == "library.pick") await Pick();
            else await Import(action);
        }
        catch (OperationCanceledException) { if (active()) channelFailed(); }
        catch (Exception) { channelFailed(); }
        finally { transferring = false; }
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
            var page = new StringBuilder(CatalogHeader(command, "found") + ",\"rev\":" + N(r.Revision) +
                ",\"recordings\":" + N(r.Count) + ",\"matched\":" + N(r.Matched) +
                ",\"offset\":" + N(r.Offset) + ",\"rows\":[");
            send(RowsJson(page, r, true));
        }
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
        bool requested = false;
        while (r.State == "running")
        {
            if (r.Revision != archive.Revision) throw new InvalidDataException();
            Notify(r);
            await Task.Delay(120);
            if (!active()) return;
            bool stopping = !requested && cancel;
            requested |= stopping;
            r = await Call(stopping ? "cancel" : "progress", NewId(), "{\"operation\":\"" + id + "\"}");
        }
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
