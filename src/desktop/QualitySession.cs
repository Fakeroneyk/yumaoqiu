using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

// The application never sends a recovered command as a new save. A lookup
// reuses the original request identity even when newer edits already exist.
internal sealed partial class CoreClient
{
    internal readonly object QualityGate = new object();

    internal QualityReceipt Quality(QualityWrite request, bool lookup, StatusReply status)
    {
        if (!lookup && (request.Recovered || status.ReadOnly ||
            request.ArchiveId != status.ArchiveId || request.Revision != status.Revision ||
            request.Recordings != status.RecordingCount)) throw new InvalidOperationException();
        return Exchange(request.Request(lookup), stream => request.Read(stream, lookup, status));
    }
}

// Distinguish ordinary non-writable comparisons from corrupt history.
internal sealed class QualityUnavailable : InvalidOperationException
{
    internal readonly string Hint;
    internal QualityUnavailable(string hint) { Hint = hint; }
}

internal sealed class QualityComparison
{
    internal readonly QualityWrite Write;
    readonly string[] before, after;
    readonly long[] origins, restored;
    internal string[] Before { get { return (string[])before.Clone(); } }
    internal string[] After { get { return (string[])after.Clone(); } }
    internal long[] Origins { get { return (long[])origins.Clone(); } }
    internal long[] RestoredOrigins { get { return restored == null ? null : (long[])restored.Clone(); } }
    internal string[] Choices { get { return Write.Answers; } }
    internal long Version { get { return Write.Version; } }
    internal long Restore { get { return Write.Restore; } }
    internal bool Changed { get; private set; }

    internal QualityComparison(QualityWrite write, HistoryRow current, HistoryRow target)
    {
        Write = write;
        before = current == null ? new[] { "unknown","unknown","unknown","unknown" } : (string[])current.Answers.Clone();
        origins = current == null ? new long[4] : (long[])current.Origins.Clone();
        if (target != null) restored = (long[])target.Origins.Clone();
        after = write.Answers;
        for (int i = 0; i < 4; i++)
        {
            if (after[i] == "keep") after[i] = before[i];
            if (after[i] != before[i]) Changed = true;
        }
    }
}

internal sealed class QualityOutcome
{
    internal readonly string State, Hint;
    internal readonly long Revision;
    internal readonly string Fingerprint;
    internal readonly HistoryClip Clip;
    internal readonly long Version, Restore, BaseRevision;
    readonly string[] choices;
    internal string[] Choices { get { return choices == null ? null : (string[])choices.Clone(); } }

    internal QualityOutcome() { State = "none"; }

    internal QualityOutcome(QualityWrite request, QualityReceipt receipt)
    {
        State = receipt.State;
        Revision = receipt.Revision;
        Hint = receipt.Hint;
        Clip = request.Clip;
        Version = request.Version;
        BaseRevision = request.Revision;
        Restore = request.Restore;
        Fingerprint = request.Fingerprint;
        choices = request.Answers;
    }
}

// One confirmation or one lookup. Pipe and file operations run off the UI
// thread. Cancel invalidates even an in-flight response, without abandoning
// a pipe reader or deleting evidence of a possibly completed transaction.
internal sealed class QualitySession
{
    enum Phase { New, WaitingForClose, Reading, Comparing, Publishing, Switching, Sending, Checking, Answered, Done }
    readonly object gate = new object(), owner;
    readonly StatusReply basis;
    readonly QualityPending pending;
    readonly Func<StatusReply> query;
    readonly Func<StatusReply,string,HistoryClip,int,HistoryPage> history;
    readonly Func<QualityWrite,bool,StatusReply,QualityReceipt> exchange;
    readonly Func<long> clock;
    Phase phase;
    SampleReply sample;
    string[] selection;
    long started;
    QualityComparison comparison;
    QualityOutcome answer;
    byte[] original;
    int originalCount, knownCount;
    long knownRevision;

    internal QualitySession(CoreClient client, string work, StatusReply status)
        : this(work, status, client.Query, client.History, client.Quality, null, client.QualityGate) { }

    internal QualitySession(string work, StatusReply status, Func<StatusReply> query,
        Func<StatusReply,string,HistoryClip,int,HistoryPage> history,
        Func<QualityWrite,bool,StatusReply,QualityReceipt> exchange, Func<long> clock,
        object owner = null)
    {
        if (status == null || !status.Ok || status.Revision < 0 || status.Revision > 999999999999L ||
            status.RecordingCount < 0 || status.RecordingCount > status.Revision) throw new InvalidDataException();
        basis = new StatusReply { Ok = true, ArchiveId = status.ArchiveId, Revision = status.Revision,
            RecordingCount = status.RecordingCount, ReadOnly = status.ReadOnly };
        this.owner = owner ?? new object();
        this.query = query;
        this.history = history;
        this.exchange = exchange;
        var timer = Stopwatch.StartNew();
        this.clock = clock ?? (() => timer.ElapsedMilliseconds);
        knownCount = basis.RecordingCount;
        knownRevision = basis.Revision;
        pending = new QualityPending(work, basis.ArchiveId, basis.ReadOnly);
    }

    internal void Cancel()
    {
        lock (gate) phase = Phase.Done;
    }

    // A refresh during the final status query or pending-file publication
    // can still revoke the write. After the send boundary the UI must drain it.
    internal bool CancelBeforeSend()
    {
        lock (gate)
        {
            if (phase == Phase.Sending || phase == Phase.Answered || phase == Phase.Done) return false;
            phase = Phase.Done;
            return true;
        }
    }

    internal StatusReply Refresh(QualityOutcome seen)
    {
        lock (gate)
        {
            Require(Phase.Answered);
            if (seen != answer) throw new InvalidOperationException();
        }
        if (!Monitor.TryEnter(owner)) throw new InvalidOperationException();
        try
        {
            var status = Fresh(false);
            lock (gate) Require(Phase.Answered);
            if (status.Revision < seen.Revision) throw new InvalidDataException();
            return status;
        }
        finally { Monitor.Exit(owner); }
    }

    void Require(Phase expected)
    {
        if (phase != expected) throw new InvalidOperationException();
    }

    void Writable()
    {
        if (basis.ReadOnly || basis.RecordingCount < 1 || basis.Revision == 999999999999L)
            throw new InvalidOperationException();
    }

    StatusReply Fresh(bool exact)
    {
        var result = query();
        if (result == null || !result.Ok || result.ArchiveId != basis.ArchiveId ||
            result.ReadOnly != basis.ReadOnly || result.Revision < knownRevision ||
            result.Revision > 999999999999L || result.RecordingCount < knownCount ||
            result.RecordingCount - knownCount > result.Revision - knownRevision ||
            (exact && result.Revision != basis.Revision)) throw new InvalidOperationException();
        // A later lookup or commit can establish a stronger lower bound than
        // the initial screen. Never erase proof after an inconsistent refresh.
        knownCount = result.RecordingCount;
        knownRevision = result.Revision;
        return result;
    }

    // Keep this short lock independent of the potentially blocking pipe or disk.
    // The authoritative core checks the lifetime again on the actual save.
    void CheckTime()
    {
        long now = clock();
        if (sample != null && (now < started || now - started >= 120000)) throw new QualityUnavailable("expired");
    }

    bool Matches(SampleReply reply, string state, string operation)
    {
        return reply != null && reply.Ok && reply.State == state && reply.Operation == operation &&
            reply.ArchiveId == basis.ArchiveId && reply.Revision == basis.Revision;
    }

    internal async Task<QualityComparison> PrepareAsync(SamplePlayback playback, int sequence,
        int inspection, string[] answers, bool motionObserved)
    {
        var closed = await playback.CloseForReview(sequence, inspection,
            (ready, first) => Begin(ready, first, answers, motionObserved));
        return await Task.Run(() => AfterClose(closed));
    }

    internal void Begin(SampleReply ready, SampleReply firstFrame, string[] answers, bool motionObserved)
    {
        lock (gate)
        {
            Require(Phase.New);
            Writable();
            if (ready == null || !Matches(ready, "ready", ready.Operation) ||
                !Matches(firstFrame, "frame", ready.Operation) || firstFrame.Ticks != 0 ||
                firstFrame.Pts != ready.FirstPts || firstFrame.Stream != ready.Stream ||
                firstFrame.Fingerprint != ready.Fingerprint || answers == null || answers.Length != 4)
                throw new InvalidDataException();
            var copy = (string[])answers.Clone();
            bool edited = false;
            foreach (string value in copy)
            {
                if (value == "keep") continue;
                if (value != "unknown" && value != "adjust" && value != "good") throw new InvalidDataException();
                edited = true;
            }
            if (!edited || motionObserved != (copy[3] == "good" || copy[3] == "adjust") ||
                (motionObserved && ready.Frames == 1)) throw new InvalidDataException();
            sample = ready;
            selection = copy;
            started = clock();
            phase = Phase.WaitingForClose;
        }
    }

    internal QualityComparison AfterClose(SampleReply closed)
    {
        lock (gate)
        {
            Require(Phase.WaitingForClose);
            phase = Phase.Reading;
            if (!Matches(closed, "closed", sample.Operation)) throw new InvalidDataException();
            CheckTime();
        }
        var clip = new HistoryClip(sample.Stream, sample.StartTicks, sample.StopTicks, sample.FirstPts, sample.Frames);
        return Compare(sample.Fingerprint, clip, null);
    }

    internal QualityComparison Restore(string fingerprint, HistoryRow target)
    {
        lock (gate)
        {
            Require(Phase.New);
            Writable();
            if (target == null || !target.BelongsTo(basis, fingerprint)) throw new InvalidDataException();
            phase = Phase.Reading;
        }
        return Compare(fingerprint, target.Clip, target);
    }

    QualityComparison Compare(string fingerprint, HistoryClip clip, HistoryRow target)
    {
        // The visible recording page may contain no row for this exact clip.
        var page = history(basis, fingerprint, clip, 0);
        if (page == null || !String.IsNullOrEmpty(page.Hint))
            throw new QualityUnavailable(page != null && page.Hint == "stale" ? "stale" : "archive");
        if (!page.Supported) throw new QualityUnavailable("unsupported");
        page.Validate(basis.Revision, clip, 0);
        var current = page.Total == 0 ? null : page.Rows[0];
        if (current != null && (!current.BelongsTo(basis, fingerprint) ||
            current.Source.Page != page || current.Source.Offset != 0 || !clip.Same(current.Source.Filter)))
            throw new InvalidDataException();
        long version = current == null ? 0 : current.Version;
        if (target == null && version == 0 && !Array.Exists(selection,v => v == "good" || v == "adjust"))
            throw new QualityUnavailable("unchanged");
        if (target != null)
        {
            if (target.Version == version && target.Json() == current.Json()) throw new QualityUnavailable("current");
            if (target.Version >= version || !target.BelongsTo(basis, fingerprint) ||
                !target.Clip.Same(clip)) throw new InvalidDataException();
            page.CheckRestore(target);
        }
        var request = new QualityWrite(Guid.NewGuid().ToString("N"), basis, fingerprint, clip, version,
            target == null ? selection : target.Answers, sample == null ? null : sample.Operation,
            target == null ? 0 : target.Version);
        lock (gate)
        {
            Require(Phase.Reading);
            CheckTime();
            comparison = new QualityComparison(request, current, target);
            phase = Phase.Comparing;
            return comparison;
        }
    }

    QualityOutcome Finish(Phase previous, QualityOutcome outcome)
    {
        lock (gate)
        {
            Require(previous);
            phase = Phase.Answered;
            return answer = outcome;
        }
    }

    internal QualityOutcome Commit(QualityComparison confirmed)
    {
        return PublishConfirmed(confirmed, null, null);
    }

    internal QualityOutcome CommitRestore(QualityComparison confirmed, QualitySession prior, QualityOutcome seen)
    {
        if (prior == null || prior == this || prior.owner != owner || seen == null)
            throw new InvalidOperationException();
        return PublishConfirmed(confirmed, prior, seen);
    }

    void Transfer(QualitySession prior, QualityOutcome seen, QualityWrite next, StatusReply current)
    {
        lock (prior.gate)
        {
            prior.Require(Phase.Answered);
            if (prior.basis.ReadOnly || seen != prior.answer || seen.State != "absent" || seen.Restore == 0 ||
                current.ArchiveId != prior.basis.ArchiveId || current.Revision < prior.knownRevision ||
                current.RecordingCount < prior.knownCount ||
                current.RecordingCount - prior.knownCount > current.Revision - prior.knownRevision)
                throw new InvalidOperationException();
            var old = QualityWrite.Recover(prior.original, current.ArchiveId, prior.originalCount);
            if (old.Id == next.Id || old.Restore != next.Restore || next.Version < old.Version ||
                old.Fingerprint != next.Fingerprint || !old.Clip.Same(next.Clip) ||
                !System.Linq.Enumerable.SequenceEqual(old.Answers, next.Answers))
                throw new InvalidDataException();
            prior.phase = Phase.Done;
        }
        pending.Replace(prior.pending, prior.original, prior.originalCount, original, originalCount, () =>
        {
            // This short section is the last cancellation point that keeps
            // the old identity. A later cancellation still prevents the send.
            lock (gate)
            {
                Require(Phase.Publishing);
                phase = Phase.Switching;
            }
        });
    }

    QualityOutcome PublishConfirmed(QualityComparison confirmed, QualitySession prior, QualityOutcome seen)
    {
        lock (gate)
        {
            Require(Phase.Comparing);
            if (comparison != confirmed || !confirmed.Changed) throw new InvalidOperationException();
            CheckTime();
            phase = Phase.Publishing;
        }
        if (!Monitor.TryEnter(owner)) throw new InvalidOperationException();
        try
        {
            var current = Fresh(true);
            var request = confirmed.Write;
            original = request.Request(false);
            lock (gate) { Require(Phase.Publishing); CheckTime(); }
            originalCount = request.Recordings;
            if (prior == null) pending.Publish(original, originalCount);
            else Transfer(prior, seen, request, current);
            lock (gate)
            {
                Require(prior == null ? Phase.Publishing : Phase.Switching);
                CheckTime();
                phase = Phase.Sending;
            }
            var receipt = exchange(request, false, current);
            if (receipt.State == "saved")
            {
                knownCount = receipt.Recordings;
                knownRevision = receipt.Revision;
            }
            return Finish(Phase.Sending, new QualityOutcome(request, receipt));
        }
        finally { Monitor.Exit(owner); }
    }

    internal QualityOutcome Lookup()
    {
        lock (gate)
        {
            Require(Phase.New);
            phase = Phase.Checking;
        }
        if (!Monitor.TryEnter(owner)) throw new InvalidOperationException();
        try
        {
            original = pending.Read();
            if (original == null) return Finish(Phase.Checking, new QualityOutcome());
            originalCount = pending.Recordings;
            var request = QualityWrite.Recover(original, basis.ArchiveId, originalCount);
            var current = Fresh(false);
            if (request.Revision > current.Revision) throw new InvalidDataException();
            var receipt = exchange(request, true, current);
            if (receipt.State == "saved" && (receipt.Revision > current.Revision ||
                receipt.Recordings > current.RecordingCount)) throw new InvalidDataException();
            return Finish(Phase.Checking, new QualityOutcome(request, receipt));
        }
        finally { Monitor.Exit(owner); }
    }

    // Clearing is separate from lookup. An absent edit must first be offered
    // back to its owner. A reader can never resolve another window's request.
    internal void Acknowledge(QualityOutcome seen)
    {
        lock (gate)
        {
            Require(Phase.Answered);
            if (basis.ReadOnly || seen != answer || (seen.State != "saved" && seen.State != "absent"))
                throw new InvalidOperationException();
            phase = Phase.Done;
        }
        if (!Monitor.TryEnter(owner)) throw new InvalidOperationException();
        try
        {
            var current = Fresh(false);
            if (current.Revision < seen.Revision) throw new InvalidOperationException();
            pending.Resolve(original, originalCount);
        }
        finally { Monitor.Exit(owner); }
    }
}
