using System;
using System.IO;
using System.Threading.Tasks;

internal sealed partial class ImportController
{
    readonly Func<StatusReply, string, HistoryClip, int, HistoryPage> readHistory;
    HistoryCommand pendingHistory;
    HistoryCursor historyPage;

    // Keep at most two pages: the visible one and the full-recording page
    // from which the user selected a clip. Never accumulate a chain of pages.
    sealed class HistoryCursor
    {
        internal int Sequence, Offset;
        internal string Fingerprint;
        internal HistoryClip Clip;
        internal HistoryPage Page;
        internal HistoryCursor Full;

        internal void CheckTransition(HistoryCursor prior, string operation, long revision)
        {
            if (operation == "history") return;
            if (operation == "all")
            {
                var expected = prior.Full.Page;
                if (Page.Supported != expected.Supported || Page.Total != expected.Total ||
                    Page.RowsJson() != expected.RowsJson()) throw new InvalidDataException();
                return;
            }
            if (operation == "older") HistoryPage.CheckAdjacent(prior.Page, Page, revision, Clip, prior.Offset);
            if (operation == "newer") HistoryPage.CheckAdjacent(Page, prior.Page, revision, Clip, Offset);
            if (Clip != null) HistoryPage.CheckSelection(Full.Page, Full.Offset, Page, Offset, Clip);
        }

        internal string Notice(long revision)
        {
            return HistoryHeader(Sequence, "found") + ",\"rev\":" + N(revision) +
                ",\"fingerprint\":\"" + Fingerprint + "\",\"supported\":" + (Page.Supported ? "true" : "false") +
                ",\"total\":" + N(Page.Total) + ",\"offset\":" + N(Offset) + ",\"clip\":" +
                (Clip == null ? "null" : Clip.Json()) + ",\"rows\":" + Page.RowsJson() + "}";
        }
    }

    internal void DismissHistory()
    {
        pendingHistory = null;
        historyPage = null;
    }

    static string HistoryHeader(int sequence, string state)
    {
        return "{\"type\":\"history\",\"seq\":" + N(sequence) + ",\"state\":\"" + state + "\"";
    }

    void HistoryFailure(HistoryCommand command, string hint)
    {
        if (active()) send(HistoryHeader(command.Sequence, "failed") + ",\"hint\":\"" + hint + "\"}");
    }

    bool HistoryTarget(HistoryCommand command)
    {
        return boundPage != null && boundPage.Revision == archive.Revision &&
            boundSequence == command.ParentSequence && command.Index >= 0 && command.Index < boundPage.Rows.Count;
    }

    HistoryCursor SelectHistory(HistoryCommand command, HistoryCursor prior)
    {
        if (boundPage == null || boundPage.Revision != archive.Revision) return null;
        var next = new HistoryCursor { Sequence = command.Sequence };
        if (command.Operation == "history")
        {
            if (!HistoryTarget(command)) return null;
            next.Fingerprint = boundPage.Rows[command.Index].Fingerprint;
            return next;
        }
        if (prior == null || command.ParentSequence != prior.Sequence) return null;
        next.Fingerprint = prior.Fingerprint;
        switch (command.Operation)
        {
            case "versions":
                if (prior.Clip != null || command.Index >= prior.Page.Rows.Count) return null;
                next.Clip = prior.Page.Rows[command.Index].Clip;
                next.Full = prior;
                break;
            case "all":
                if (prior.Full == null) return null;
                next.Offset = prior.Full.Offset;
                break;
            case "older": case "newer":
                long offset = prior.Offset + (command.Operation == "older" ? 20L : -20L);
                if (offset < 0 || offset >= prior.Page.Total || offset > Int32.MaxValue) return null;
                next.Offset = (int)offset;
                next.Clip = prior.Clip;
                next.Full = prior.Full;
                break;
            default: return null;
        }
        return next;
    }

    async Task History(HistoryCommand command)
    {
        var prior = historyPage;
        historyPage = null;
        var next = SelectHistory(command, prior);
        if (next == null) { HistoryFailure(command, "stale"); return; }
        var status = new StatusReply {
            Ok = archive.Ok, Revision = archive.Revision, ArchiveId = archive.ArchiveId,
            RecordingCount = archive.RecordingCount, ReadOnly = archive.ReadOnly
        };

        pendingHistory = command;
        catalogPending = true;
        try
        {
            var request = Task.Run(() => readHistory(status, next.Fingerprint, next.Clip, next.Offset));
            if (await Task.WhenAny(request, Task.Delay(14500)) != request)
            {
                if (pendingHistory == command) HistoryFailure(command, "timeout");
                await request;
                return;
            }
            var page = await request;
            if (!active() || pendingHistory != command) return;
            if (archive.Revision != status.Revision || archive.ArchiveId != status.ArchiveId ||
                boundPage == null || command.Sequence != catalogSequence)
            {
                HistoryFailure(command, "stale");
                return;
            }
            if (!String.IsNullOrEmpty(page.Hint))
            {
                if (page.Hint == "stale") boundPage = null;
                HistoryFailure(command, page.Hint);
                return;
            }
            next.Page = page;
            try { next.CheckTransition(prior, command.Operation, status.Revision); }
            catch (InvalidDataException) { HistoryFailure(command, "invalid"); return; }
            historyPage = next;
            send(next.Notice(status.Revision));
        }
        finally { pendingHistory = null; catalogPending = false; }
    }
}
