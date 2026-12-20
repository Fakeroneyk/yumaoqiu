using System;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed partial class ImportController
{
    internal LibraryRow QualitySelection(QualityAction request, out HistoryRow target)
    {
        target = null;
        if (Busy || !listed || boundPage == null || archive.Revision != boundPage.Revision) return null;
        if (request.Kind == "preview")
        {
            if (inspected == null || inspected.Sequence != request.Parent || inspected.ParentSequence != boundSequence ||
                request.Sample != sampleSequence || request.Sample != catalogSequence ||
                inspected.Index < 0 || inspected.Index >= boundPage.Rows.Count) return null;
            return boundPage.Rows[inspected.Index];
        }
        var cursor = historyPage;
        if (request.Kind != "restore" || cursor == null || request.Parent != cursor.Sequence ||
            cursor.Sequence != catalogSequence || request.Index >= cursor.Page.Rows.Count) return null;
        target = cursor.Page.Rows[request.Index];
        if (!target.BelongsTo(archive,cursor.Fingerprint)) return null;
        return boundPage.Rows.Find(r => r.Fingerprint == cursor.Fingerprint);
    }

    internal void QualityUpdated(long revision)
    {
        if (Busy || revision <= archive.Revision) throw new InvalidOperationException();
        archive.Revision = revision;
        boundPage = null;
        DismissHistory();
        DismissInspection(0);
    }
}

internal sealed partial class StudioWindow
{
    // Owned by the UI thread. Wait for each operation to drain before the next
    // one. Never open a second pipe reader, even after a cancellation or refresh.
    sealed class Review
    {
        internal readonly QualityAction Request;
        internal QualitySession Session;
        internal QualityDialog Dialog;
        internal TaskCompletionSource<bool> Handoff;
        internal long Deadline, Version, Revision;
        internal string State = "failed", Hint = "";
        internal bool Cancelled, Publishing;
        internal Review(QualityAction request) { Request = request; }
    }

    Review review;
    int lastReview, pendingCheck;
    bool qualityPending;

    static string Q(long value) { return DesktopProtocol.Integer(value); }

    void QualityNotice(int seq, string state, string hint, long version = 0, int generation = 0)
    {
        if (!SampleActive()) return;
        view.CoreWebView2.PostWebMessageAsJson("{\"type\":\"quality\",\"seq\":" + Q(seq) +
            ",\"state\":\"" + state + "\",\"hint\":\"" + hint + "\",\"pending\":" + (qualityPending ? "true" : "false") +
            ",\"rev\":" + Q(previous.Revision) + ",\"version\":" + Q(version) + ",\"generation\":" + Q(generation) + "}");
    }

    bool HasPending(StatusReply status)
    {
        return new QualityPending(work,status.ArchiveId,status.ReadOnly).Read() != null;
    }

    // Scan only the local pending file here. A lookup uses the pipe and must
    // wait for an explicit request while the library and playback are idle.
    async void InspectPending()
    {
        int ticket = ++pendingCheck;
        var status = previous;
        bool found = true;
        string hint = "";
        try { found = await Task.Run(() => HasPending(status)); }
        catch (Exception) { hint = "archive"; }
        if (ended || ticket != pendingCheck || status != previous || !SampleActive()) return;
        qualityPending = found;
        if (found) qualityExit.Arm();
        try { QualityNotice(0,found ? "pending" : "none",hint); }
        catch (Exception) { Finish("CHANNEL"); }
    }

    void CancelReview(bool shuttingDown = false)
    {
        var item = review;
        if (item == null) return;
        if (shuttingDown || !item.Publishing || (item.Session != null && item.Session.CancelBeforeSend()))
        {
            item.Cancelled = true;
            if (item.Session != null) item.Session.Cancel();
        }
        if (item.Handoff != null) item.Handoff.TrySetResult(false);
        if (item.Dialog != null && !item.Dialog.IsDisposed) item.Dialog.DialogResult = DialogResult.Cancel;
    }

    void ReviewTick()
    {
        if (review == null) return;
        if (!SampleActive()) { Finish("CHANNEL"); return; }
        if (review.Deadline != 0 && elapsed.ElapsedMilliseconds >= review.Deadline)
        {
            if (review.Dialog == null) Finish("TIMEOUT");
            else
            {
                review.Hint = "expired";
                CancelReview();
            }
        }
    }

    void HandleReview(QualityAction input)
    {
        if (input.Kind == "cancel" || input.Kind == "received" || input.Kind == "conflict")
        {
            if (review == null || review.Request.Sequence != input.Sequence) return;
            if (input.Kind == "cancel") CancelReview();
            else if (review.Handoff != null) review.Handoff.TrySetResult(input.Kind == "received");
            return;
        }
        if (input.Sequence <= lastReview) return;
        if (review != null || qualityExit.Pending || refreshQueued || requestDeadline != 0 || imports == null ||
            imports.Busy || afterPlayback != null || (input.Kind != "preview" && playback != null))
        {
            QualityNotice(input.Sequence,"failed","busy");
            return;
        }
        if (input.Kind != "lookup" && previous.ReadOnly)
        {
            QualityNotice(input.Sequence,"failed","readonly");
            return;
        }
        if (input.Kind == "preview" && (playback == null || playback.Sequence != input.Sample ||
            playback.Inspection != input.Parent || !playback.Available))
        {
            QualityNotice(input.Sequence,"failed","stale");
            return;
        }
        qualityExit.Arm();
        review = new Review(input);
        RunReview(review);
    }

    void RequireLive(Review item)
    {
        if (item.Cancelled || item != review || !SampleActive() || qualityExit.Pending)
            throw new OperationCanceledException();
        if (item.Deadline != 0 && elapsed.ElapsedMilliseconds >= item.Deadline)
            throw new QualityUnavailable("expired");
    }

    async Task VerifySelection(Review item)
    {
        RequireLive(item);
        const string query =
            "(()=>{const get=id=>document.getElementById(id),d=document.documentElement.dataset;" +
            "if(!get('qualityProgress').open||!d.qualityRequest)return null;" +
            "const [op,,page,index]=d.qualityRequest.split(':'), h=get('historyDialog')?.open," +
            "s=get('sourceDialog')?.open, rows=get('historyRows');" +
            "if(op==='quality.restore'&&(!h||s||rows.dataset.page!==page||" +
            "!rows.children[index]?.querySelector('.historyRestore:enabled')))return null;" +
            "if(op==='quality.preview'&&(!s||h||d.qualityDirty!=='true'))return null;" +
            "if(op==='quality.lookup'&&(h||s))return null;return d.qualityRequest})()";
        var result = await view.ExecuteScriptAsync(query);
        RequireLive(item);
        if (!item.Request.PageMatches(result)) throw new QualityUnavailable("stale");
    }

    async Task<DialogResult> Question(Review item, QualityDialog dialog, bool expiring)
    {
        using (dialog)
        {
            // WebView callbacks must have unwound before ShowDialog pumps messages.
            await VerifySelection(item);
            await Task.Yield();
            RequireLive(item);
            item.Deadline = expiring ? elapsed.ElapsedMilliseconds + 120000 : 0;
            item.Dialog = dialog;
            dialog.Opacity = Opacity;
            DialogResult answer;
            try { answer = dialog.ShowDialog(this); }
            finally { item.Dialog = null; }
            RequireLive(item);
            item.Deadline = elapsed.ElapsedMilliseconds + 45000;
            if (answer == DialogResult.Yes || answer == DialogResult.No) await VerifySelection(item);
            return answer;
        }
    }

    async Task<bool> Approve(Review item, QualityComparison comparison, string name)
    {
        var decision = await Question(item,new QualityDialog(comparison,name),comparison.Restore == 0);
        if (comparison.Changed && decision == DialogResult.Yes) return true;
        item.State = "cancelled";
        if (!comparison.Changed) item.Hint = "unchanged";
        return false;
    }

    async Task<QualityOutcome> StartReview(Review item)
    {
        var input = item.Request;
        if (input.Kind == "lookup") return await Task.Run(() => item.Session.Lookup());
        if (qualityPending) throw new QualityUnavailable("conflict");
        HistoryRow target;
        var row = imports.QualitySelection(input,out target);
        if (row == null) throw new QualityUnavailable("stale");
        QualityComparison comparison;
        if (input.Kind == "preview")
        {
            var owner = playback;
            if (owner == null || owner.Inspection != input.Parent || owner.Sequence != input.Sample || !owner.Available)
                throw new QualityUnavailable("expired");
            comparison = await item.Session.PrepareAsync(owner,input.Sample,input.Parent,input.Answers,input.Motion);
        }
        else comparison = await Task.Run(() => item.Session.Restore(row.Fingerprint,target));
        if (comparison.Write.Fingerprint != row.Fingerprint) throw new InvalidDataException();
        if (!await Approve(item,comparison,row.Name)) return null;
        HistoryRow selected;
        if (imports.QualitySelection(input,out selected) != row || target != selected)
            throw new QualityUnavailable("stale");
        item.Publishing = qualityPending = true;
        return await Task.Run(() => item.Session.Commit(comparison));
    }

    async Task<bool> ReturnDraft(Review item, QualityOutcome result)
    {
        await VerifySelection(item);
        var receipt = item.Handoff = new TaskCompletionSource<bool>();
        try
        {
            view.CoreWebView2.PostWebMessageAsJson("{\"type\":\"qualityReturn\",\"seq\":" + Q(item.Request.Sequence) +
                ",\"fingerprint\":\"" + result.Fingerprint + "\",\"clip\":" + result.Clip.Json() +
                ",\"choices\":[\"" + String.Join("\",\"",result.Choices) + "\"]}");
            if (await Task.WhenAny(receipt.Task,Task.Delay(5000)) != receipt.Task || !await receipt.Task) return false;
            await Task.Yield();
            var received = await view.ExecuteScriptAsync(
                "document.documentElement.dataset.qualityDirty==='true' && document.documentElement.dataset.qualityHandoff");
            await VerifySelection(item);
            return received == "\"" + Q(item.Request.Sequence) + "\"";
        }
        finally { item.Handoff = null; }
    }

    // library.query reads archived metadata only, including for missing sources.
    string RecordingName(StatusReply current, string fingerprint)
    {
        for (long offset = 0; offset < current.RecordingCount; offset += 20)
        {
            var page = client.Library("query",Guid.NewGuid().ToString("N"),current,"{\"offset\":" + Q(offset) + "}");
            if (page.State == "failed" || page.Count != current.RecordingCount || page.Offset != offset ||
                page.Revision != current.Revision || page.Rows.Count != Math.Min(20L,current.RecordingCount-offset))
                throw new InvalidDataException();
            var row = page.Rows.Find(r => r.Fingerprint == fingerprint);
            if (row != null) return row.Name;
        }
        throw new InvalidDataException();
    }

    async Task RecoverRestore(Review item, QualityOutcome result, StatusReply current, HistoryRow target)
    {
        // The old request was proven absent. Keep it until the user has seen and
        // separately approved a new comparison based on today's exact clip.
        var name = await Task.Run(() => RecordingName(current,result.Fingerprint));
        var next = await Task.Run(() => new QualitySession(client,work,current));
        RequireLive(item);
        var comparison = await Task.Run(() => next.Restore(result.Fingerprint,target));
        if (!await Approve(item,comparison,name)) return;
        item.Publishing = true;
        var prior = item.Session;
        item.Session = next;
        // Keep the exact prior request until its replacement is durable.
        await Task.Run(() => prior.Refresh(result));
        await VerifySelection(item);
        var published = await Task.Run(() => next.CommitRestore(comparison, prior, result));
        await DeliverReview(item,published);
    }

    async Task DeliverReview(Review item, QualityOutcome result)
    {
        RequireLive(item);
        if (result.State == "none")
        {
            item.State = "none";
            qualityPending = false;
            return;
        }
        qualityPending = true;
        if (result.State == "failed")
        {
            item.Hint = result.Hint == "expired" || result.Hint == "stale" || result.Hint == "conflict" ?
                result.Hint : "archive";
            return;
        }
        var current = await Task.Run(() => item.Session.Refresh(result));
        RequireLive(item);
        if (!current.Ok || current.ArchiveId != previous.ArchiveId || current.ReadOnly != previous.ReadOnly ||
            current.RecordingCount != previous.RecordingCount || current.Revision < previous.Revision ||
            current.Revision >= 1000000000000L || current.Revision < result.Revision ||
            (item.Publishing && (current.Revision != previous.Revision+1 || result.Revision != current.Revision)))
            throw new QualityUnavailable("stale");
        var proof = await Task.Run(() => QualityProof.Read(result,current,
            offset => client.History(current,result.Fingerprint,result.Clip,offset)));
        RequireLive(item);
        if (result.State == "saved")
        {
            item.State = "saved";
            item.Version = result.Revision;
            item.Revision = current.Revision;
        }
        else item.State = "pending";
        var decision = await Question(item,new QualityDialog(result,proof.Current,current.ReadOnly),false);
        if (current.ReadOnly || decision == DialogResult.Cancel) return;
        if (result.State == "absent")
        {
            if (decision == DialogResult.Yes)
            {
                if (result.Restore != 0)
                {
                    await RecoverRestore(item,result,current,proof.Target);
                    return;
                }
                if (!await ReturnDraft(item,result))
                {
                    item.State = "failed";
                    item.Hint = "conflict";
                    return;
                }
                item.State = "returned";
            }
            else if (decision == DialogResult.No) item.State = "discarded";
            else return;
        }
        else if (decision != DialogResult.Yes) return;
        RequireLive(item);
        item.Publishing = true;
        await Task.Run(() => item.Session.Acknowledge(result));
        qualityPending = false;
    }

    async Task RunChecks(Review item)
    {
        item.Deadline = elapsed.ElapsedMilliseconds + 45000;
        await VerifySelection(item);
        // Unmatched or future messages cannot consume the renderer sequence
        // or hide a pending lookup notice that is still being read on startup.
        lastReview = item.Request.Sequence;
        ++pendingCheck;
        // Disk access is separate from the playback pump. No pipe exchange
        // happens here, including when an old pending file blocks the preview.
        var status = previous;
        qualityPending = await Task.Run(() => HasPending(status));
        item.Session = await Task.Run(() => new QualitySession(client,work,status));
        await VerifySelection(item);
        var result = await StartReview(item);
        if (result != null) await DeliverReview(item,result);
    }

    async void RunReview(Review item)
    {
        var input = item.Request;
        try
        {
            try { await RunChecks(item); }
            catch (QualityUnavailable error) { item.Hint = error.Hint; }
            catch (OperationCanceledException) { item.Cancelled = true; }
            catch (Exception)
            {
                item.Hint = "archive";
                // A publication or a read may have stopped between two durable
                // disk changes. Only a fresh lookup can settle this.
                qualityPending = true;
            }
            if (ended || !SampleActive()) return;
            if (item.Cancelled && item.Publishing && item.State != "saved")
            {
                try { qualityPending = await Task.Run(() => HasPending(previous)); }
                catch (Exception) { qualityPending = true; }
                if (ended || !SampleActive()) return;
            }
            if (item.State == "saved" && item.Hint.Length != 0)
            {
                // The archive and history were already independently checked.
                // A failed acknowledgement leaves this exact receipt pending.
                item.Hint = "";
                qualityPending = true;
            }
            if (item.State != "saved")
            {
                if (item.Cancelled) item.State = "cancelled";
                else if (item.Hint == "unchanged") item.State = "cancelled";
                else if (item.Hint.Length != 0) item.State = "failed";
            }
            if (item.Revision > previous.Revision) imports.QualityUpdated(item.Revision);
            int generation = item.State == "saved" && input.Kind == "preview" ? input.Generation : 0;
            QualityNotice(input.Sequence,item.State,item.Hint,item.Version,generation);
        }
        catch (Exception) { Finish("CHANNEL"); }
        finally
        {
            if (item.Session != null) item.Session.Cancel();
            if (input.Sequence == lastReview && input.Kind == "preview" && playback != null &&
                playback.Sequence == input.Sample) playback.Cancel(null);
            review = null;
        }
    }
}
