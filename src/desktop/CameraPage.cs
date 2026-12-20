using System;
using System.Collections.Generic;
using System.IO;
using System.Text.RegularExpressions;

// One immutable selection. Never take a path, arbitrary JSON or a writer token.
internal sealed class CameraQuery
{
    internal readonly string Archive, Fingerprint, View;
    internal readonly long Revision, Offset;
    internal readonly long? Parent;
    internal readonly int Limit;

    internal CameraQuery(StatusReply status, string fingerprint, string view, long? parent, long offset, int limit)
    {
        if (status == null || !status.Ok || !Id(status.ArchiveId) ||
            status.Revision < 0 || status.Revision > 999999999999L ||
            !Regex.IsMatch(fingerprint ?? "", @"\A[0-9a-f]{64}\z") ||
            limit < 1 || limit > 20 || offset < 0 || offset > 999999999999L || offset % limit != 0)
            throw new InvalidDataException();
        switch (view)
        {
            case "events": case "sections":
                if (parent != null) throw new InvalidDataException();
                break;
            case "scans": case "stable": case "risks": case "opinions": case "anchors":
                if (parent == null || parent < 2 || parent > status.Revision) throw new InvalidDataException();
                break;
            default: throw new InvalidDataException();
        }
        Archive = status.ArchiveId;
        Revision = status.Revision;
        Fingerprint = fingerprint;
        View = view;
        Parent = parent;
        Offset = offset;
        Limit = limit;
    }

    internal static bool Id(string value) { return Regex.IsMatch(value ?? "", @"\A[0-9a-f]{32}\z"); }

    internal bool SameSource(CameraQuery other)
    {
        return Archive == other.Archive && Fingerprint == other.Fingerprint && Revision == other.Revision;
    }
}

// Exact decimal integers accommodate an exclusive end beyond Int64.MaxValue.
internal sealed class CameraSummary
{
    internal long Head, Events, Pending, Links;
    internal int Stream, Rotation, Frames, Sections, Numerator, Denominator;
    internal decimal First, End;

    internal void Validate(long revision)
    {
        int a = Numerator, b = Denominator;
        while (b != 0) { int r = a % b; a = b; b = r; }
        if (Numerator < 1 || Denominator < 1 || a != 1 || Rotation % 90 != 0 ||
            Frames < 1 || Sections < 1 || Sections > Frames ||
            End - First < Frames || End > (decimal)Int64.MaxValue * 2 ||
            First + Frames - 1 > Int64.MaxValue || (Frames == 1 && End - First > Int64.MaxValue) ||
            Events < 1 || Events >= Head || Head > revision || Pending + Links > Events)
            throw new InvalidDataException();
    }

    internal void CheckBoundary(int ordinal, decimal pts)
    {
        CheckFrame(pts);
        int remaining = Frames - ordinal - 1;
        if (ordinal < 0 || remaining < 0 || pts < First + ordinal ||
            pts + remaining > Int64.MaxValue || End - pts <= remaining ||
            (remaining == 0 && End - pts > Int64.MaxValue))
            throw new InvalidDataException();
    }

    internal bool Same(CameraSummary other)
    {
        return other != null && Head == other.Head && Events == other.Events && Pending == other.Pending &&
            Links == other.Links && Stream == other.Stream && Rotation == other.Rotation &&
            Frames == other.Frames && Sections == other.Sections && Numerator == other.Numerator &&
            Denominator == other.Denominator && First == other.First && End == other.End;
    }

    internal void CheckFrame(decimal value)
    {
        if (value < First || value >= End || value > Int64.MaxValue || (Frames == 1 && value != First))
            throw new InvalidDataException();
    }
}

internal sealed class CameraSpan
{
    internal decimal First;
    internal decimal? Stop;

    internal void Validate(CameraSummary summary)
    {
        summary.CheckFrame(First);
        if (Stop != null)
        {
            summary.CheckFrame(Stop.Value);
            if (Stop <= First) throw new InvalidDataException();
        }
    }

    internal bool Contains(decimal pts) { return First <= pts && (Stop == null || pts < Stop); }
}

internal sealed class CameraRow
{
    internal string Kind, Level, Reason, Direction;
    internal long Revision, Scan, Index, Edit, Review, Anchors, Position;
    internal long? Survey;
    internal decimal First, Ticks, Pts;
    internal decimal? Cut;
    internal CameraSpan Span;
    internal int Start, Stop;
    internal bool Undone, Retained, Pending;
    internal string[] Blocked, Cuts;
    internal Dictionary<string,long> Counts;

    internal void CheckOpinion(CameraSummary summary, bool manual)
    {
        if ((Level == "MANUAL") != manual || (Cut == null) != (Reason == "dismiss"))
            throw new InvalidDataException();
        if (Cut != null)
        {
            summary.CheckFrame(Cut.Value);
            if (Cut == summary.First || !Span.Contains(Cut.Value)) throw new InvalidDataException();
        }
    }

    internal void CheckEvent(CameraSummary summary)
    {
        switch (Kind)
        {
            case "scan":
                if (Level == "MANUAL" || Counts["scans"] < 1 || Counts["stable"] != 0)
                    throw new InvalidDataException();
                break;
            case "adopt": case "adjust":
                if (Scan < 2 || Scan >= Revision) throw new InvalidDataException();
                break;
            case "undo":
                if (Edit < 2 || Edit >= Revision) throw new InvalidDataException();
                break;
            case "edit": CheckOpinion(summary, true); break;
            case "survey":
                if (Anchors < 1 || Anchors > summary.Frames ||
                    Anchors > (Span.Stop ?? summary.End) - Span.First) throw new InvalidDataException();
                break;
            case "link":
                summary.CheckFrame(First);
                if (Review < 2 || Review >= Revision || Review == Survey) throw new InvalidDataException();
                break;
        }
        if (Survey != null && (Survey < 2 || Survey >= Revision)) throw new InvalidDataException();
    }
}

internal sealed class CameraPage
{
    internal readonly CameraQuery Query;
    internal object Owner;
    bool hasParent;
    CameraSpan anchorExtent;
    string scanLevel;
    internal readonly List<CameraRow> Rows = new List<CameraRow>();
    internal string State, Availability, Error, Hint;
    internal bool Retry;
    internal CameraSummary Summary;
    internal long Total;

    internal CameraPage(CameraQuery query) { Query = query; }

    static void Require(bool valid)
    {
        if (!valid) throw new InvalidDataException();
    }

    static void Seam(string view, CameraRow before, CameraRow after)
    {
        if (view == "events") Require(before.Revision > after.Revision);
        else if (view == "sections")
            Require(before.Stop == after.Start && before.Span.Stop == after.Span.First);
        else Require(after.Position == before.Position + 1);
    }

    internal void Validate()
    {
        Require(Rows.Count == Math.Min(Query.Limit, Math.Max(0L, Total - Query.Offset)));
        if (Availability != "available")
        {
            Require(Summary == null && Total == 0 && Query.Parent == null);
            return;
        }
        var s = Summary;
        Require(s != null);
        s.Validate(Query.Revision);
        if (Query.View == "events") Require(Total == s.Events);
        if (Query.View == "sections") Require(Total == s.Sections);
        if (Query.Parent.HasValue)
        {
            Require(Query.Parent <= s.Head && Total <= 1048576);
            if (Query.View == "stable") Require(Total == 0);
            if (Query.View == "scans" || Query.View == "anchors") Require(Total > 0);
        }
        var anchors = new HashSet<decimal>();
        if (Query.View == "anchors") Require(Total <= s.Frames);
        int pending = 0, links = 0;
        for (int i = 0; i < Rows.Count; i++)
        {
            CameraRow row = Rows[i];
            long n = Query.Offset + i;
            if (row.Span != null) row.Span.Validate(s);
            if (i != 0) Seam(Query.View, Rows[i-1], row);
            if (Query.View == "events")
            {
                Require(row.Revision <= s.Head - n && row.Revision >= Total - n + 1);
                if (n == 0) Require(row.Revision == s.Head);
                row.CheckEvent(s);
                if (row.Pending) pending++;
                if (row.Kind == "link") links++;
            }
            else if (Query.View == "sections")
            {
                Require(row.Start >= n && row.Stop <= s.Frames - (Total - n - 1) && row.Start < row.Stop &&
                        (row.Start == 0) == (n == 0) && (row.Span.First == s.First) == (n == 0) &&
                        (row.Stop == s.Frames) == (n + 1 == Total) &&
                        (row.Span.Stop == null) == (n + 1 == Total) &&
                        row.Ticks == (row.Span.Stop ?? s.End) - row.Span.First &&
                        row.Ticks >= row.Stop - row.Start && (n != 0 || row.Cuts.Length == 0));
                s.CheckBoundary(row.Start, row.Span.First);
                if (row.Span.Stop.HasValue) s.CheckBoundary(row.Stop, row.Span.Stop.Value);
            }
            else
            {
                Require(row.Position == n);
                if (Query.View == "opinions") row.CheckOpinion(s, false);
                if (Query.View == "anchors")
                {
                    s.CheckFrame(row.Pts);
                    Require(anchors.Add(row.Pts));
                }
            }
        }
        if (Query.View == "events")
            Require(pending <= s.Pending && links <= s.Links &&
                    s.Pending + s.Links - pending - links <= Total - Rows.Count);
    }

    // Never combine pages from different snapshots. No predecessor chain is retained.
    internal void CheckRelated(CameraPage prior)
    {
        Require(State == "history" && prior.State == "history" && Summary != null &&
                Summary.Same(prior.Summary) && Query.SameSource(prior.Query));
        if (Query.View == prior.Query.View)
        {
            Require(Query.Parent == prior.Query.Parent && Total == prior.Total &&
                    Query.Limit == prior.Query.Limit && Rows.Count > 0 && prior.Rows.Count > 0);
            var left = Query.Offset < prior.Query.Offset ? this : prior;
            var right = left == this ? prior : this;
            Require(left.Query.Offset + left.Query.Limit == right.Query.Offset);
            Seam(Query.View, left.Rows[left.Rows.Count-1], right.Rows[0]);
            if (!Query.Parent.HasValue) return;
            Require(prior.hasParent);
            anchorExtent = prior.anchorExtent;
            scanLevel = prior.scanLevel;
            if (Query.View == "anchors")
                foreach (var row in Rows) Require(!prior.Rows.Exists(r => r.Pts == row.Pts));
        }
        else
        {
            Require(prior.Query.View == "events" && Query.Parent.HasValue && Query.Offset == 0);
            var parent = prior.Rows.Find(r => r.Revision == Query.Parent);
            Require(parent != null);
            if (Query.View == "anchors")
            {
                Require(parent.Kind == "survey" && Total == parent.Anchors);
                anchorExtent = new CameraSpan { First = parent.Span.First, Stop = parent.Span.Stop };
            }
            else
            {
                Require(parent.Kind == "scan" && Total == parent.Counts[Query.View]);
                scanLevel = parent.Level;
            }
        }
        // Carry only the verified parent constraints across page boundaries.
        if (Query.View == "anchors")
            foreach (var row in Rows) Require(anchorExtent.Contains(row.Pts));
        if (Query.View == "opinions")
            foreach (var row in Rows) Require(row.Level == scanLevel);
        hasParent = true;
    }
}
