using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

// A clip is identified on the original stream clock, never by rounded ms.
internal sealed class HistoryClip
{
    internal readonly int Stream, Frames;
    internal readonly long StartTicks, StopTicks, FirstPts;

    internal HistoryClip(int stream, long start, long stop, long first, int frames)
    {
        if (stream < 0 || stream > 31 || start < 0 || stop <= start || stop - start > 600000 ||
            frames < 1 || frames > 1024 || frames > stop - start ||
            first <= Int64.MinValue + start || first > Int64.MaxValue - (stop - start))
            throw new InvalidDataException();
        Stream = stream;
        StartTicks = start;
        StopTicks = stop;
        FirstPts = first;
        Frames = frames;
    }

    internal bool Same(HistoryClip other)
    {
        return other != null && Stream == other.Stream && Frames == other.Frames &&
            StartTicks == other.StartTicks && StopTicks == other.StopTicks && FirstPts == other.FirstPts;
    }

    internal string Json()
    {
        return "{\"stream\":" + DesktopProtocol.Integer(Stream) +
            ",\"startTicks\":\"" + StartTicks.ToString(CultureInfo.InvariantCulture) +
            "\",\"stopTicks\":\"" + StopTicks.ToString(CultureInfo.InvariantCulture) +
            "\",\"firstPts\":\"" + FirstPts.ToString(CultureInfo.InvariantCulture) +
            "\",\"frames\":" + DesktopProtocol.Integer(Frames) + "}";
    }
}

internal sealed class HistoryRow
{
    internal HistoryClip Clip;
    internal long Version, Previous, Restore;
    internal bool Observed;
    internal static readonly string[] Keys = { "court", "feet", "far", "shake" };
    internal readonly string[] Answers = new string[4];
    internal readonly long[] Origins = new long[4];

    // Only the host holds the binding. The UI may select a displayed row,
    // never submit the archive, original-frame coordinates or answers to restore.
    internal HistoryPage.Binding Source { get; private set; }
    int index;

    internal void Bind(HistoryPage.Binding page, int position)
    {
        if (Source != null) throw new InvalidOperationException();
        Source = page;
        index = position;
    }

    internal bool BelongsTo(StatusReply status, string recording)
    {
        return Source != null && Source.Matches(status, recording, index, this);
    }

    internal void Validate()
    {
        // Revision zero initializes an empty archive. The recording must have
        // been imported in an earlier revision than any of its checks.
        if (Version < 2 || Previous == 1 || Previous >= Version ||
            Restore == 1 || (Restore != 0 && Restore >= Previous) ||
            Observed != (Origins[3] == Version) || (Clip.Frames == 1 && Origins[3] != 0))
            throw new InvalidDataException();
        // A manual edit with four inherited, known values cannot change
        // anything, even when the preceding version is on another page.
        bool known = false, canChange = Restore != 0;
        for (int i = 0; i < Keys.Length; i++)
        {
            long origin = Origins[i];
            if ((Answers[i] == "unknown") != (origin == 0) || origin == 1 ||
                (Restore != 0 ? origin > Restore : (origin != Version && origin > Previous)))
                throw new InvalidDataException();
            if (origin != 0) known = true;
            if (origin == 0 || origin == Version) canChange = true;
        }
        // A target at revision two must itself be a first check. It cannot
        // have withdrawn all conclusions from an earlier revision.
        if (!canChange || (!known && (Previous == 0 || Restore == 2))) throw new InvalidDataException();
    }

    // Also used at the seam of two pages. A newly chosen answer can keep
    // the old value but acquire a new origin if another answer changed.
    internal void CheckPrevious(HistoryRow older)
    {
        if (older == null || !Clip.Same(older.Clip) || Previous != older.Version)
            throw new InvalidDataException();
        bool changed = false;
        for (int i = 0; i < Keys.Length; i++)
        {
            if (Answers[i] != older.Answers[i]) changed = true;
            if (Restore == 0 && Origins[i] != 0 && Origins[i] != Version &&
                (Answers[i] != older.Answers[i] || Origins[i] != older.Origins[i]))
                throw new InvalidDataException();
        }
        if (!changed) throw new InvalidDataException();
    }

    internal string Json()
    {
        var answers = new StringBuilder();
        var origins = new StringBuilder();
        for (int i = 0; i < Keys.Length; i++)
        {
            string field = (i == 0 ? "" : ",") + "\"" + Keys[i] + "\":";
            answers.Append(field).Append('"').Append(Answers[i]).Append('"');
            origins.Append(field).Append(DesktopProtocol.Integer(Origins[i]));
        }
        return "{\"clip\":" + Clip.Json() + ",\"version\":" + DesktopProtocol.Integer(Version) +
            ",\"previous\":" + DesktopProtocol.Integer(Previous) +
            ",\"restore\":" + DesktopProtocol.Integer(Restore) +
            ",\"answers\":{" + answers + "},\"origins\":{" + origins + "},\"observed\":" +
            (Observed ? "true" : "false") + ",\"cameraVersion\":null,\"courtVersion\":null}";
    }
}

internal sealed class HistoryPage
{
    internal string Hint;
    internal bool Supported;
    internal long Total;
    internal readonly List<HistoryRow> Rows = new List<HistoryRow>();

    // One shared, bounded page. An identical row in a contradictory
    // history must not authorize restoring a different view of the archive.
    internal sealed class Binding
    {
        internal readonly HistoryPage Page;
        internal readonly int Offset;
        internal readonly HistoryClip Filter;
        readonly string archive, fingerprint, rows;
        readonly long revision, total;
        readonly int recordings;

        internal Binding(HistoryPage page, StatusReply status, string recording, HistoryClip filter, int offset)
        {
            Page = page;
            Offset = offset;
            Filter = filter;
            archive = status.ArchiveId;
            revision = status.Revision;
            recordings = status.RecordingCount;
            fingerprint = recording;
            total = page.Total;
            rows = page.RowsJson();
            for (int i = 0; i < page.Rows.Count; i++) page.Rows[i].Bind(this, i);
        }

        internal bool Matches(StatusReply status, string recording, int index, HistoryRow row)
        {
            return status.ArchiveId == archive && status.Revision == revision && status.RecordingCount == recordings &&
                fingerprint == recording &&
                Page.Supported && Page.Hint == null && total == Page.Total && index < Page.Rows.Count &&
                Page.Rows[index] == row && row.Clip != null && rows == Page.RowsJson();
        }
    }

    internal string RowsJson()
    {
        var result = new StringBuilder("[");
        foreach (var row in Rows)
        {
            if (result.Length != 1) result.Append(',');
            result.Append(row.Json());
        }
        return result.Append(']').ToString();
    }

    // A visible version supplies all four facts. An older version outside
    // the page may be partially constrained by multiple visible references.
    sealed class Evidence
    {
        internal HistoryClip Clip;
        internal HistoryRow Row;
        internal bool AllUnknown { get { return Array.TrueForAll(answers, v => v == "unknown"); } }
        internal bool NeedsEarlier;
        readonly string[] answers = new string[4];
        readonly long[] origins = new long[4];

        internal void Require(HistoryRow row, int i)
        {
            if (answers[i] != null && (answers[i] != row.Answers[i] || origins[i] != row.Origins[i]))
                throw new InvalidDataException();
            answers[i] = row.Answers[i];
            origins[i] = row.Origins[i];
        }
    }

    internal static void CheckAdjacent(HistoryPage newer, HistoryPage older, long revision,
                                       HistoryClip clip, int newerOffset)
    {
        if (newer == null || older == null || newer.Hint != null || older.Hint != null ||
            newer.Total != older.Total || newer.Supported != older.Supported ||
            newerOffset < 0 || newerOffset > Int32.MaxValue - 20 || newerOffset % 20 != 0 ||
            newer.Rows.Count != 20 || older.Rows.Count < 1 || older.Rows.Count > 20)
            throw new InvalidDataException();
        var pair = new HistoryPage { Total = newer.Total, Supported = newer.Supported };
        pair.Rows.AddRange(newer.Rows);
        pair.Rows.AddRange(older.Rows);
        pair.Validate(revision, clip, newerOffset, 40);
    }

    internal void Validate(long revision, HistoryClip clip, int offset)
    {
        Validate(revision, clip, offset, 20);
    }

    void Validate(long revision, HistoryClip clip, int offset, int capacity)
    {
        if ((!Supported && Total != 0) || (Total > 0 && Total >= revision) ||
            Rows.Count != Math.Min(capacity, Math.Max(0L, Total - offset)))
            throw new InvalidDataException();
        if (Rows.Count == 0) return;

        long remaining = Total - offset - Rows.Count;
        long newer = revision - offset + 1;
        foreach (var row in Rows)
        {
            if (row.Version >= newer || row.Version < remaining + 2 ||
                (clip != null && !clip.Same(row.Clip)))
                throw new InvalidDataException();
            newer = row.Version;
        }
        if (clip != null && remaining > 0 && Rows[Rows.Count - 1].Previous < remaining + 1)
            throw new InvalidDataException();
        var links = new RevisionLinks();
        links.Add(this);
        links.CheckOrder();
        links.CheckPage(this, offset, clip);
    }

    // A reference to a hidden revision fixes its owner and may fix one
    // or all of its answers. Reconcile both views without fetching an
    // unbounded history, even when their visible versions do not overlap.
    sealed class RevisionLinks
    {
        readonly SortedDictionary<long, Evidence> facts = new SortedDictionary<long, Evidence>();

        Evidence At(long version, HistoryClip clip)
        {
            Evidence entry;
            if (!facts.TryGetValue(version, out entry))
                facts.Add(version, entry = new Evidence { Clip = clip });
            if (!entry.Clip.Same(clip)) throw new InvalidDataException();
            return entry;
        }

        internal void Add(HistoryPage page)
        {
            foreach (var row in page.Rows)
            {
                var current = At(row.Version, row.Clip);
                if (current.Row != null && current.Row.Json() != row.Json()) throw new InvalidDataException();
                current.Row = row;
                var previous = row.Previous == 0 ? null : At(row.Previous, row.Clip);
                var restored = row.Restore == 0 ? null : At(row.Restore, row.Clip);
                for (int i = 0; i < HistoryRow.Keys.Length; ++i)
                {
                    current.Require(row, i);
                    if (restored != null) restored.Require(row, i);
                    if (row.Origins[i] == 0 || row.Origins[i] == row.Version) continue;
                    At(row.Origins[i], row.Clip).Require(row, i);
                    if (restored == null) previous.Require(row, i);
                }
            }
        }

        internal void CheckOrder()
        {
            var latest = new Dictionary<string, long>();
            foreach (var fact in facts)
            {
                var entry = fact.Value;
                string key = entry.Clip.Json();
                long previous;
                latest.TryGetValue(key, out previous);
                if (entry.Row != null)
                {
                    if (entry.Row.Previous != previous) throw new InvalidDataException();
                    if (previous != 0 && facts[previous].Row != null)
                        entry.Row.CheckPrevious(facts[previous].Row);
                }
                // A fully withdrawn version is never the initial check.
                // Reserve a slot for its older, otherwise unseen predecessor.
                entry.NeedsEarlier = previous == 0 && entry.AllUnknown;
                latest[key] = fact.Key;
            }
        }

        internal void CheckPage(HistoryPage page, int offset, HistoryClip clip)
        {
            long before = offset, after = page.Total - offset - page.Rows.Count;
            foreach (var fact in facts)
            {
                if (clip != null && !clip.Same(fact.Value.Clip)) continue;
                if (fact.Value.NeedsEarlier) --after;
                if (fact.Key > page.Rows[0].Version) --before;
                else if (fact.Key < page.Rows[page.Rows.Count - 1].Version) --after;
                else if (!page.Rows.Exists(row => row.Version == fact.Key)) throw new InvalidDataException();
            }
            if (before < 0 || after < 0) throw new InvalidDataException();
        }

        // Ascend from the earliest possible check (revision two). Between
        // a known revision and its stated predecessor there is no room for
        // another version of this clip. An inferred, unseen row can have
        // unknown predecessors, except where other clips own the revisions.
        internal void CheckCapacity(HistoryClip clip, long total)
        {
            long possible = 0, prior = 1, occupied = 0;
            foreach (var fact in facts)
            {
                if (!clip.Same(fact.Value.Clip)) { occupied++; continue; }
                possible += fact.Value.Row == null ? fact.Key - prior - occupied : 1;
                prior = fact.Key;
                occupied = 0;
            }
            if (total > possible) throw new InvalidDataException();
        }

        internal void CheckGap(long higher, long lower, int slots)
        {
            foreach (var fact in facts)
                if (fact.Key < higher && fact.Key > lower && --slots < 0) throw new InvalidDataException();
        }

        internal void CheckSlots(HistoryPage full, int fullOffset, HistoryPage filtered, int offset, HistoryClip clip)
        {
            int matching = full.Rows.FindAll(row => row.Clip.Same(clip)).Count;
            if (matching == 0) throw new InvalidDataException();
            long prefix = fullOffset, suffix = full.Total - fullOffset - full.Rows.Count;
            foreach (var fact in facts)
            {
                if (clip.Same(fact.Value.Clip)) continue;
                if (fact.Value.NeedsEarlier) --suffix;
                if (fact.Key > full.Rows[0].Version) --prefix;
                if (fact.Key < full.Rows[full.Rows.Count - 1].Version) --suffix;
            }

            // In the filtered history, the matches on the recording page
            // form a contiguous run. Count how many slots can precede it.
            long lower = Math.Max(0L, filtered.Total - matching - suffix);
            long upper = Math.Min(prefix, filtered.Total - matching);
            for (int i = 0; i < filtered.Rows.Count; i++)
            {
                var row = filtered.Rows[i];
                long rank = (long)offset + i;
                if (row.Version > full.Rows[0].Version) lower = Math.Max(lower, rank + 1);
                else if (row.Version < full.Rows[full.Rows.Count - 1].Version)
                    upper = Math.Min(upper, rank - matching);
                else
                {
                    foreach (var entry in full.Rows)
                        if (entry.Version > row.Version && entry.Clip.Same(clip)) --rank;
                    lower = Math.Max(lower, rank);
                    upper = Math.Min(upper, rank);
                }
            }
            // Two non-overlapping runs can still be exactly adjacent.
            // Their link pins the number of matches before this page.
            var newest = full.Rows.Find(row => row.Clip.Same(clip));
            var oldest = full.Rows.FindLast(row => row.Clip.Same(clip));
            if (filtered.Rows[filtered.Rows.Count - 1].Previous == newest.Version)
            {
                long at = (long)offset + filtered.Rows.Count;
                lower = Math.Max(lower, at);
                upper = Math.Min(upper, at);
            }
            if (oldest.Previous == filtered.Rows[0].Version)
            {
                long at = (long)offset - matching;
                lower = Math.Max(lower, at);
                upper = Math.Min(upper, at);
            }
            if (oldest.Previous == 0) lower = Math.Max(lower, filtered.Total - matching);
            else upper = Math.Min(upper, filtered.Total - matching - 1);
            if (lower > upper) throw new InvalidDataException();
        }
    }

    // Reconcile the bounded set of exact-clip pages read during binary
    // search. Repeated references must agree even across unvisited gaps.
    internal static void CheckReadPages(SortedDictionary<int,HistoryPage> pages, long revision, HistoryClip clip)
    {
        HistoryPage previous = null;
        int prior = 0;
        var links = new RevisionLinks();
        foreach (var entry in pages)
        {
            var page = entry.Value;
            if (page.Rows.Count == 0) throw new InvalidDataException();
            if (previous != null)
            {
                if (page.Total != previous.Total) throw new InvalidDataException();
                int gap = entry.Key - prior - previous.Rows.Count;
                if (gap == 0) CheckAdjacent(previous,page,revision,clip,prior);
                else if (gap < 0 || previous.Rows[previous.Rows.Count-1].Previous - page.Rows[0].Version < gap)
                    throw new InvalidDataException();
            }
            links.Add(page);
            previous = page;
            prior = entry.Key;
        }
        links.CheckOrder();
        previous = null;
        foreach (var entry in pages)
        {
            links.CheckPage(entry.Value,entry.Key,clip);
            if (previous != null)
                links.CheckGap(previous.Rows[previous.Rows.Count-1].Version,entry.Value.Rows[0].Version,
                    entry.Key-prior-previous.Rows.Count);
            previous = entry.Value;
            prior = entry.Key;
        }
        links.CheckCapacity(clip,pages[0].Total);
    }

    internal void CheckRestore(HistoryRow target)
    {
        var source = target.Source;
        if (source == null || Rows.Count == 0 || !Supported) throw new InvalidDataException();
        var links = new RevisionLinks();
        links.Add(source.Page);
        links.Add(this);
        links.CheckOrder();
        links.CheckPage(source.Page, source.Offset, source.Filter);
        links.CheckPage(this, 0, target.Clip);
        links.CheckCapacity(target.Clip, Total);
        if (source.Filter == null)
        {
            links.CheckSlots(source.Page, source.Offset, this, 0, target.Clip);
            return;
        }
        if (!target.Clip.Same(source.Filter) || Total != source.Page.Total)
            throw new InvalidDataException();
        if (source.Offset == 0)
        {
            if (RowsJson() != source.Page.RowsJson()) throw new InvalidDataException();
            return;
        }
        var oldest = Rows[Rows.Count-1];
        var prior = source.Page.Rows[0];
        long gap = source.Offset - Rows.Count;
        if (gap == 0) oldest.CheckPrevious(prior);
        else if (oldest.Previous - prior.Version < gap) throw new InvalidDataException();
    }

    internal static void CheckSelection(HistoryPage full, int fullOffset, HistoryPage filtered,
                                        int offset, HistoryClip clip)
    {
        if (clip == null || full.Rows.Count == 0 || filtered.Rows.Count == 0)
            throw new InvalidDataException();
        var links = new RevisionLinks();
        links.Add(full);
        links.Add(filtered);
        links.CheckOrder();
        links.CheckPage(full, fullOffset, null);
        links.CheckPage(filtered, offset, clip);
        links.CheckSlots(full, fullOffset, filtered, offset, clip);
    }
}

internal static partial class DesktopProtocol
{
    static void CheckHistory(string id, StatusReply status, string fingerprint, int offset)
    {
        if (status == null || !status.Ok || status.Revision < 0 || status.Revision > MaxRevision ||
            !Regex.IsMatch(status.ArchiveId ?? "", @"\A[0-9a-f]{32}\z") ||
            !Regex.IsMatch(id ?? "", @"\A[0-9a-f]{32}\z") ||
            !Regex.IsMatch(fingerprint ?? "", @"\A[0-9a-f]{64}\z") || offset < 0 || offset % 20 != 0)
            throw new InvalidDataException();
    }

    internal static byte[] HistoryRequest(string id, StatusReply status, string fingerprint, HistoryClip clip, int offset)
    {
        CheckHistory(id, status, fingerprint, offset);
        string request = "{\"v\":1,\"op\":\"quality.history\",\"id\":\"" + id +
            "\",\"archive\":\"" + status.ArchiveId + "\",\"rev\":" + Integer(status.Revision) +
            ",\"body\":{\"fingerprint\":\"" + fingerprint + "\",\"clip\":" +
            (clip == null ? "null" : clip.Json()) + ",\"offset\":" + Integer(offset) + "}}\n";
        return Encoding.ASCII.GetBytes(request);
    }

    internal static HistoryPage ReadHistory(Stream stream, string id, StatusReply status,
                                            string fingerprint, HistoryClip clip, int offset)
    {
        CheckHistory(id, status, fingerprint, offset);
        var page = new StatusReader(ReadLine(stream)).History(id, status.Revision, fingerprint, clip, offset);
        if (page.Rows.Count != 0) new HistoryPage.Binding(page, status, fingerprint, clip, offset);
        return page;
    }

    sealed partial class StatusReader
    {
        long HistoryTime()
        {
            string text = Token(20);
            long value;
            if (!Int64.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out value) ||
                text != value.ToString(CultureInfo.InvariantCulture))
                throw new InvalidDataException();
            return value;
        }

        HistoryClip HistoryRange()
        {
            int stream = 0, frames = 0;
            long start = 0, stop = 0, first = 0;
            var fields = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "stream": stream = (int)Number(31); break;
                    case "startTicks": start = HistoryTime(); break;
                    case "stopTicks": stop = HistoryTime(); break;
                    case "firstPts": first = HistoryTime(); break;
                    case "frames": frames = (int)Number(1024); break;
                    default: throw new InvalidDataException();
                }
            });
            if (fields.Count != 5) throw new InvalidDataException();
            return new HistoryClip(stream, start, stop, first, frames);
        }

        void HistoryValues(HistoryRow row, bool answers)
        {
            var fields = Fields(delegate(string key)
            {
                int i = Array.IndexOf(HistoryRow.Keys, key);
                if (i < 0) throw new InvalidDataException();
                if (answers) row.Answers[i] = Choice("unknown", "good", "adjust");
                else row.Origins[i] = Number(MaxRevision);
            });
            if (fields.Count != HistoryRow.Keys.Length) throw new InvalidDataException();
        }

        HistoryRow HistoryEntry()
        {
            var row = new HistoryRow();
            var fields = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "clip": row.Clip = HistoryRange(); break;
                    case "version": row.Version = Number(MaxRevision); break;
                    case "previous": row.Previous = Number(MaxRevision); break;
                    case "restore": row.Restore = Number(MaxRevision); break;
                    case "answers": HistoryValues(row, true); break;
                    case "origins": HistoryValues(row, false); break;
                    case "observed": row.Observed = Flag(); break;
                    case "cameraVersion": case "courtVersion": Need('n'); NeedLiteral("ull"); break;
                    default: throw new InvalidDataException();
                }
            });
            if (fields.Count != 9) throw new InvalidDataException();
            row.Validate();
            return row;
        }

        void HistoryResult(HistoryPage page, string fingerprint, int offset)
        {
            var fields = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "fingerprint": if (Token() != fingerprint) throw new InvalidDataException(); break;
                    case "supported": page.Supported = Flag(); break;
                    case "offset": if (Number(Int32.MaxValue) != offset) throw new InvalidDataException(); break;
                    case "total": page.Total = Number(MaxRevision); break;
                    case "rows":
                        Need('[');
                        if (Take(']')) break;
                        do
                        {
                            if (page.Rows.Count == 20) throw new InvalidDataException();
                            page.Rows.Add(HistoryEntry());
                        } while (Take(','));
                        Need(']');
                        break;
                    default: throw new InvalidDataException();
                }
            });
            if (fields.Count != 5) throw new InvalidDataException();
        }

        static bool HistoryError(string code, string hint, bool retry)
        {
            switch (code)
            {
                case "INVALID": return !retry && hint == "invalid";
                case "DENIED": return !retry && hint == "denied";
                case "CONFLICT": return !retry && hint == "conflict";
                case "BUSY": return retry && hint == "busy";
                case "NO_SPACE": return retry && hint == "space";
                case "MISSING": return retry && hint == "missing";
                case "STALE": return retry && hint == "stale";
                case "UNAVAILABLE": return hint == "archive";
                default: return false;
            }
        }

        internal HistoryPage History(string id, long revision, string fingerprint, HistoryClip clip, int offset)
        {
            var page = new HistoryPage();
            bool ok = false, retry = false;
            string error = "";
            var top = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "id": if (Token() != id) throw new InvalidDataException(); break;
                    case "ok": ok = Flag(); break;
                    case "rev": if (Number(MaxRevision) != revision) throw new InvalidDataException(); break;
                    case "result": HistoryResult(page, fingerprint, offset); break;
                    case "error": error = Token(); break;
                    case "hint": page.Hint = Token(); break;
                    case "retry": retry = Flag(); break;
                    default: throw new InvalidDataException();
                }
            });
            WhiteSpace();
            if (pos != wire.Length) throw new InvalidDataException();
            if (ok && top.SetEquals(new[] { "id", "ok", "rev", "result" }))
                page.Validate(revision, clip, offset);
            else if (ok || !top.SetEquals(new[] { "id", "ok", "error", "retry", "hint" }) ||
                     !HistoryError(error, page.Hint, retry))
                throw new InvalidDataException();
            return page;
        }
    }
}
