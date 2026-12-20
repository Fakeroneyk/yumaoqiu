using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;

internal static partial class DesktopProtocol
{
    internal static byte[] CameraRequest(CameraQuery query, string operation, string id, string command)
    {
        if (query == null || !CameraQuery.Id(operation) || !CameraQuery.Id(id))
            throw new InvalidDataException();
        string body;
        if (command == "camera.history" && operation == id)
            body = "{\"fingerprint\":\"" + query.Fingerprint + "\",\"view\":\"" + query.View +
                "\",\"event\":" + (query.Parent.HasValue ? Integer(query.Parent.Value) : "null") +
                ",\"offset\":" + Integer(query.Offset) + ",\"limit\":" + Integer(query.Limit) + "}";
        else if ((command == "library.progress" || command == "library.cancel") && operation != id)
            body = "{\"operation\":\"" + operation + "\"}";
        else throw new InvalidDataException();
        string text = "{\"v\":1,\"op\":\"" + command + "\",\"id\":\"" + id + "\",\"archive\":\"" +
            query.Archive + "\",\"rev\":" + Integer(query.Revision) + ",\"body\":" + body + "}\n";
        return Encoding.ASCII.GetBytes(text);
    }

    internal static CameraPage ReadCamera(Stream stream, CameraQuery query, string operation, string id)
    {
        if (query == null || !CameraQuery.Id(operation) || !CameraQuery.Id(id))
            throw new InvalidDataException();
        return new StatusReader(ReadLine(stream)).Camera(query, operation, id);
    }

    sealed partial class StatusReader
    {
        static void Expect(bool test)
        {
            if (!test) throw new InvalidDataException();
        }

        bool CameraNull()
        {
            if (!Take('n')) return false;
            NeedLiteral("ull");
            return true;
        }

        decimal CameraInteger(bool frame)
        {
            string text = Token(20);
            decimal value;
            if (!Decimal.TryParse(text, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out value) ||
                text != value.ToString(CultureInfo.InvariantCulture) || value <= Int64.MinValue ||
                (frame && value > Int64.MaxValue)) throw new InvalidDataException();
            return value;
        }

        CameraSummary CameraHeader()
        {
            var s = new CameraSummary();
            var keys = Fields(delegate(string k)
            {
                switch (k)
                {
                    case "head": s.Head = Number(MaxRevision); break;
                    case "frames": s.Frames = (int)Number(20000000); break;
                    case "stream": s.Stream = (int)Number(31); break;
                    case "rotation": s.Rotation = (int)Number(270); break;
                    case "first": s.First = CameraInteger(true); break;
                    case "end": s.End = CameraInteger(false); break;
                    case "numerator": case "denominator":
                        decimal n = CameraInteger(true);
                        Expect(n >= 1 && n <= Int32.MaxValue);
                        if (k == "numerator") s.Numerator = (int)n;
                        else s.Denominator = (int)n;
                        break;
                    case "events": s.Events = Number(MaxRevision); break;
                    case "sections": s.Sections = (int)Number(20000000); break;
                    case "pending": s.Pending = Number(MaxRevision); break;
                    case "links": s.Links = Number(MaxRevision); break;
                    default: throw new InvalidDataException();
                }
            });
            Expect(keys.Count == 12);
            return s;
        }

        CameraSpan CameraInterval()
        {
            var span = new CameraSpan();
            var keys = Fields(delegate(string k)
            {
                if (k == "first") span.First = CameraInteger(true);
                else if (k == "stop") { if (!CameraNull()) span.Stop = CameraInteger(true); }
                else throw new InvalidDataException();
            });
            Expect(keys.Count == 2);
            return span;
        }

        string[] CameraReasons(bool cuts)
        {
            var entries = new List<string>();
            Need('[');
            if (!Take(']'))
            {
                do
                {
                    var reason = cuts ? Choice("cut", "motion", "lines") :
                        Choice("conflict", "fade", "lines", "motion", "occlusion", "uncertain", "unscanned", "unstable");
                    if (entries.Count > 0) Expect(String.CompareOrdinal(entries[entries.Count-1], reason) < 0);
                    entries.Add(reason);
                } while (Take(','));
                Need(']');
            }
            return entries.ToArray();
        }

        Dictionary<string,long> ScanCounts()
        {
            var counts = new Dictionary<string,long>(StringComparer.Ordinal);
            var fields = Fields(delegate(string k)
            {
                Expect(k == "scans" || k == "stable" || k == "risks" || k == "opinions");
                counts.Add(k, Number(1048576));
            });
            Expect(fields.Count == 4);
            return counts;
        }

        CameraRow CameraEntry(string view)
        {
            var r = new CameraRow();
            var keys = Fields(delegate(string k)
            {
                switch (k)
                {
                    case "revision": r.Revision = Number(MaxRevision); break;
                    case "kind": r.Kind = Choice("scan","adopt","adjust","edit","undo","confirm","survey","remove","link"); break;
                    case "scan": r.Scan = Number(MaxRevision); break;
                    case "index": r.Index = Number(1048575); break;
                    case "position": r.Position = Number(1048575); break;
                    case "edit": r.Edit = Number(MaxRevision); break;
                    case "review": r.Review = Number(MaxRevision); break;
                    case "survey": if (!CameraNull()) r.Survey = Number(MaxRevision); break;
                    case "level": r.Level = Choice("NORMAL","FINE","MANUAL"); break;
                    case "span": if (!CameraNull()) r.Span = CameraInterval(); break;
                    case "cut": if (!CameraNull()) r.Cut = CameraInteger(true); break;
                    case "reason":
                        r.Reason = view == "risks" ? Choice("motion","fade","occlusion","lines","uncertain") :
                            Choice("dismiss","cut","motion","lines");
                        break;
                    case "pending": r.Pending = Flag(); break;
                    case "undone": r.Undone = Flag(); break;
                    case "retained": r.Retained = Flag(); break;
                    case "direction": r.Direction = Choice("baseline-a","baseline-b","sideline-a","sideline-b"); break;
                    case "counts": r.Counts = ScanCounts(); break;
                    case "anchors": r.Anchors = Number(1048576); break;
                    case "first": r.First = CameraInteger(true); break;
                    case "pts": r.Pts = CameraInteger(true); break;
                    case "ticks": r.Ticks = CameraInteger(false); break;
                    case "start": r.Start = (int)Number(20000000); break;
                    case "stop": r.Stop = (int)Number(20000000); break;
                    case "cuts": r.Cuts = CameraReasons(true); break;
                    case "blocked": r.Blocked = CameraReasons(false); break;
                    default: throw new InvalidDataException();
                }
            });
            Expect(!keys.Contains("span") || r.Kind == "adjust" || r.Span != null);
            string shape;
            if (view == "events")
            {
                switch (r.Kind)
                {
                    case "scan": shape = "level pending counts"; break;
                    case "adopt": shape = "scan"; break;
                    case "adjust": shape = "scan index undone span"; break;
                    case "edit": shape = "span cut reason level undone"; break;
                    case "undo": shape = "edit"; break;
                    case "confirm": shape = "span"; break;
                    case "survey": shape = "span anchors direction retained"; break;
                    case "remove": Expect(r.Survey.HasValue); shape = "survey"; break;
                    case "link": shape = "first review survey"; break;
                    default: throw new InvalidDataException();
                }
                shape = "kind revision " + shape;
            }
            else if (view == "sections") shape = "start stop span ticks blocked cuts";
            else if (view == "anchors") shape = "position pts";
            else if (view == "opinions") shape = "position span cut reason level";
            else if (view == "risks") shape = "position span reason";
            else shape = "position span";
            Expect(keys.SetEquals(shape.Split(' ')));
            return r;
        }

        void CameraResult(CameraPage page, string operation, bool initial)
        {
            var q = page.Query;
            var keys = Fields(delegate(string k)
            {
                switch (k)
                {
                    case "state": page.State = Choice("running", "history", "cancelled"); break;
                    case "phase": Choice("waiting"); break;
                    case "done": case "total":
                        long n = Number(MaxRevision);
                        if (k == "done") Expect(n == 0);
                        else page.Total = n;
                        break;
                    case "operation": Expect(Token() == operation); break;
                    case "archive": Expect(Token() == q.Archive); break;
                    case "fingerprint": Expect(Token() == q.Fingerprint); break;
                    case "view": Expect(Token() == q.View); break;
                    case "event": Expect(q.Parent.HasValue ? Number(MaxRevision) == q.Parent : CameraNull()); break;
                    case "offset": Expect(Number(MaxRevision) == q.Offset); break;
                    case "limit": Expect(Number(20) == q.Limit); break;
                    case "availability": page.Availability = Choice("empty","unsupported","available"); break;
                    case "summary": if (!CameraNull()) page.Summary = CameraHeader(); break;
                    case "rows":
                        Need('[');
                        if (Take(']')) break;
                        do
                        {
                            Expect(page.Rows.Count < q.Limit);
                            page.Rows.Add(CameraEntry(q.View));
                        } while (Take(','));
                        Need(']');
                        break;
                    default: throw new InvalidDataException();
                }
            });
            if (page.State == "running")
                Expect(page.Total == 0 && keys.SetEquals(new[] { "state","phase","done","total" }));
            else if (!initial && page.State == "cancelled") Expect(keys.Count == 1);
            else
            {
                Expect(!initial && page.State == "history" && keys.SetEquals(new[] {
                    "state","operation","archive","fingerprint","view","event","offset","limit",
                    "availability","summary","total","rows" }));
                page.Validate();
            }
        }

        internal CameraPage Camera(CameraQuery query, string operation, string id)
        {
            var page = new CameraPage(query);
            bool ok = false;
            var keys = Fields(delegate(string k)
            {
                switch (k)
                {
                    case "id": Expect(Token() == id); break;
                    case "ok": ok = Flag(); break;
                    case "rev": Expect(Number(MaxRevision) == query.Revision); break;
                    case "result": CameraResult(page, operation, id == operation); break;
                    case "error": page.Error = Token(); break;
                    case "retry": page.Retry = Flag(); break;
                    case "hint": page.Hint = Token(); break;
                    default: throw new InvalidDataException();
                }
            });
            WhiteSpace();
            Expect(pos == wire.Length);
            if (ok) Expect(keys.SetEquals(new[] { "id","ok","rev","result" }));
            else
            {
                Expect(keys.SetEquals(new[] { "id","ok","error","retry","hint" }));
                Expect(HistoryError(page.Error, page.Hint, page.Retry) ||
                       (page.Error == "UNAVAILABLE" && page.Retry && page.Hint == "timeout"));
                page.State = "error";
            }
            return page;
        }
    }
}
