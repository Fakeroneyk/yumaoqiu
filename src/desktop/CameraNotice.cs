using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;

// Re-encode the validated, typed page. Text values are closed protocol enums
// or window-local IDs. Never forward the pipe payload or a file identity.
internal static class CameraNotice
{
    static string N(long value) { return DesktopProtocol.Integer(value); }
    static string Q(string value) { return "\"" + value + "\""; }
    static string Flag(bool value) { return value ? "true" : "false"; }
    static string Exact(decimal? value)
    {
        return value.HasValue ? Q(value.Value.ToString(CultureInfo.InvariantCulture)) : "null";
    }

    static string Span(CameraSpan span)
    {
        return span == null ? "null" : "{\"first\":" + Exact(span.First) + ",\"stop\":" + Exact(span.Stop) + "}";
    }

    static string Reasons(string[] values)
    {
        return "[" + String.Join(",", Array.ConvertAll(values, Q)) + "]";
    }

    static string Header(CameraSummary s)
    {
        if (s == null) return "null";
        return "{\"head\":" + N(s.Head) + ",\"events\":" + N(s.Events) + ",\"pending\":" + N(s.Pending) +
            ",\"links\":" + N(s.Links) + ",\"stream\":" + N(s.Stream) + ",\"rotation\":" + N(s.Rotation) +
            ",\"frames\":" + N(s.Frames) + ",\"sections\":" + N(s.Sections) + ",\"numerator\":" +
            N(s.Numerator) + ",\"denominator\":" + N(s.Denominator) + ",\"first\":" + Exact(s.First) +
            ",\"end\":" + Exact(s.End) + "}";
    }

    static string Opinion(CameraRow row)
    {
        return ",\"span\":" + Span(row.Span) + ",\"level\":" + Q(row.Level) +
            ",\"reason\":" + Q(row.Reason) + ",\"cut\":" + Exact(row.Cut);
    }

    static string Event(CameraRow row)
    {
        switch (row.Kind)
        {
            case "scan":
                var counts = new List<string>();
                foreach (var key in new[] { "scans", "stable", "risks", "opinions" })
                    counts.Add(Q(key) + ":" + N(row.Counts[key]));
                return ",\"pending\":" + Flag(row.Pending) + ",\"level\":" + Q(row.Level) +
                    ",\"counts\":{" + String.Join(",", counts) + "}";
            case "adopt": return ",\"scan\":" + N(row.Scan);
            case "adjust": return ",\"scan\":" + N(row.Scan) + ",\"index\":" + N(row.Index) +
                ",\"undone\":" + Flag(row.Undone) + ",\"span\":" + Span(row.Span);
            case "edit": return Opinion(row) + ",\"undone\":" + Flag(row.Undone);
            case "undo": return ",\"edit\":" + N(row.Edit);
            case "confirm": return ",\"span\":" + Span(row.Span);
            case "survey": return ",\"direction\":" + Q(row.Direction) + ",\"span\":" + Span(row.Span) +
                ",\"anchors\":" + N(row.Anchors) + ",\"retained\":" + Flag(row.Retained);
            case "remove": return ",\"survey\":" + N(row.Survey.Value);
            case "link": return ",\"first\":" + Exact(row.First) + ",\"review\":" + N(row.Review) +
                ",\"survey\":" + (row.Survey.HasValue ? N(row.Survey.Value) : "null");
            default: throw new InvalidDataException();
        }
    }

    static string Entry(string view, CameraRow row)
    {
        string position = "{\"position\":" + N(row.Position);
        switch (view)
        {
            case "events": return "{\"revision\":" + N(row.Revision) + ",\"kind\":" + Q(row.Kind) + Event(row) + "}";
            case "sections": return "{\"start\":" + N(row.Start) + ",\"stop\":" + N(row.Stop) +
                ",\"span\":" + Span(row.Span) + ",\"ticks\":" + Exact(row.Ticks) +
                ",\"blocked\":" + Reasons(row.Blocked) + ",\"cuts\":" + Reasons(row.Cuts) + "}";
            case "scans": case "stable": return position + ",\"span\":" + Span(row.Span) + "}";
            case "risks": return position + ",\"span\":" + Span(row.Span) + ",\"reason\":" + Q(row.Reason) + "}";
            case "opinions": return position + Opinion(row) + "}";
            case "anchors": return position + ",\"pts\":" + Exact(row.Pts) + "}";
            default: throw new InvalidDataException();
        }
    }

    internal static string Rows(CameraPage page)
    {
        return "[" + String.Join(",", page.Rows.ConvertAll(r => Entry(page.Query.View, r))) + "]";
    }

    static string Prefix(int seq) { return "{\"type\":\"camera\",\"seq\":" + N(seq); }

    internal static string Cancelled(int seq) { return Prefix(seq) + ",\"state\":\"cancelled\"}"; }

    internal static string Failed(int seq, string hint)
    {
        return Prefix(seq) + ",\"state\":\"failed\",\"hint\":" + Q(hint) + "}";
    }

    internal static string History(int seq, string token, CameraPage page)
    {
        var q = page.Query;
        return Prefix(seq) + ",\"state\":\"history\",\"rev\":" + N(q.Revision) +
            ",\"token\":" + Q(token) + ",\"view\":" + Q(q.View) +
            ",\"event\":" + (q.Parent.HasValue ? N(q.Parent.Value) : "null") +
            ",\"offset\":" + N(q.Offset) + ",\"limit\":" + N(q.Limit) +
            ",\"availability\":" + Q(page.Availability) + ",\"summary\":" + Header(page.Summary) +
            ",\"total\":" + N(page.Total) + ",\"rows\":" + Rows(page) + "}";
    }
}
