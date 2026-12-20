using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

internal class LibraryRow
{
    internal string Name = "", Mode = "", Fingerprint = "";
    internal long Size, Version;
    internal CatalogLabels Labels, Prior;
}

internal sealed class LibraryReply : LibraryRow
{
    internal string Hint = "", State = "", Phase = "";
    internal long Free, CopyBytes, Done, Total, Revision;
    internal int Count, Offset, Matched;
    internal string Codec = "", Rotation = "";
    internal long Width, Height, Frames, Stream, DurationMs;
    internal readonly List<LibraryRow> Rows = new List<LibraryRow>();
}

internal sealed class CatalogLabels
{
    internal string Session, Opponent, Goal;

    internal bool Same(CatalogLabels other)
    {
        return Session == other.Session && Opponent == other.Opponent && Goal == other.Goal;
    }

    internal bool Empty { get { return Session == "" && Opponent == "" && Goal == ""; } }

    internal string Json(bool forCore)
    {
        Func<string, string> quote = DesktopProtocol.FilenameJson;
        if (forCore)
            quote = text => "\"" + Convert.ToBase64String(Encoding.UTF8.GetBytes(text)) + "\"";
        return "{\"session\":" + quote(Session) + ",\"opponent\":" + quote(Opponent) +
               ",\"goal\":" + quote(Goal) + "}";
    }
}

internal sealed class CatalogCommand
{
    internal int Sequence, FindSequence, Offset, Index;
    internal long Version;
    internal CatalogLabels Labels;
    internal bool Write { get { return FindSequence != 0; } }
}

internal sealed class HistoryCommand
{
    internal string Operation;
    internal int Sequence, ParentSequence, Index;
}

internal sealed class SourceCommand
{
    internal string Operation;
    internal int Sequence, ParentSequence, Index;
}

internal static partial class DesktopProtocol
{
    const long MaxSafe = 9007199254740991L;
    const long MaxRevision = 999999999999L;
    static readonly Encoding StrictUtf8 = new UTF8Encoding(false, true);

    internal static bool LibraryAction(string message)
    {
        switch (message)
        {
            case "library.pick": case "library.cancel":
            case "library.import:managed": case "library.import:reference":
            case "library.prev": case "library.next": return true;
            default: return CatalogAction(message) != null || SourceAction(message) != null || HistoryAction(message) != null;
        }
    }

    // The Unicode scalar limit precedes trimming. StrictUtf8 rejects lone
    // surrogates and invalid byte sequences. Never normalize stored names.
    static string CatalogText(string encoded, bool input)
    {
        if (encoded.Length > 428) throw new InvalidDataException();
        try
        {
            var bytes = Convert.FromBase64String(encoded);
            if (Convert.ToBase64String(bytes) != encoded) throw new InvalidDataException();
            string text = StrictUtf8.GetString(bytes);
            int count = 0;
            foreach (char c in text)
            {
                if (Char.IsLowSurrogate(c)) continue;
                if (++count > 80 || Char.IsControl(c) || c == '\u061c' || c == '\u200e' || c == '\u200f' ||
                    (c >= '\u2028' && c <= '\u202e') || (c >= '\u2066' && c <= '\u2069'))
                    throw new InvalidDataException();
            }
            string value = text.Trim();
            if (!input && value != text) throw new InvalidDataException();
            return value;
        }
        catch (FormatException) { throw new InvalidDataException(); }
        catch (DecoderFallbackException) { throw new InvalidDataException(); }
    }

    static long CatalogNumber(string token, long min, long max)
    {
        long value;
        if (token.Length > 16 || !Int64.TryParse(token, NumberStyles.None, CultureInfo.InvariantCulture, out value) ||
            value < min || value > max || Integer(value) != token)
            throw new InvalidDataException();
        return value;
    }

    // The page can select a row, never supply a clip, an archive or a cursor.
    internal static HistoryCommand HistoryAction(string message)
    {
        if (message == null || message.Length > 48) return null;
        string[] parts = message.Split(':');
        int length;
        switch (parts[0])
        {
            case "library.history": case "library.versions": length = 4; break;
            case "library.older": case "library.newer": case "library.all": length = 3; break;
            default: return null;
        }
        if (parts.Length != length) return null;
        try
        {
            int sequence = (int)CatalogNumber(parts[1], 2, Int32.MaxValue);
            return new HistoryCommand {
                Operation = parts[0].Substring("library.".Length), Sequence = sequence,
                ParentSequence = (int)CatalogNumber(parts[2], 1, sequence - 1),
                Index = length == 4 ? (int)CatalogNumber(parts[3], 0, 19) : -1
            };
        }
        catch (InvalidDataException) { return null; }
    }

    internal static SourceCommand SourceAction(string message)
    {
        if (message == null || message.Length > 48) return null;
        string[] parts = message.Split(':');
        int length;
        switch (parts[0])
        {
            case "library.inspect": case "library.verify": case "library.locate": length = 4; break;
            case "library.relink": length = 3; break;
            case "library.stop": length = 2; break;
            default: return null;
        }
        if (parts.Length != length) return null;
        try
        {
            var command = new SourceCommand {
                Operation = parts[0].Substring("library.".Length),
                Sequence = (int)CatalogNumber(parts[1], 1, Int32.MaxValue)
            };
            if (length >= 3) command.ParentSequence = (int)CatalogNumber(parts[2], 1, command.Sequence - 1);
            if (length == 4) command.Index = (int)CatalogNumber(parts[3], 0, 19);
            return command;
        }
        catch (InvalidDataException) { return null; }
    }

    internal static CatalogCommand CatalogAction(string message)
    {
        if (message == null || message.Length > 1400) return null;
        string[] parts = message.Split(':');
        bool write = parts[0] == "library.annotate";
        if (write ? parts.Length != 8 : parts[0] != "library.find" || parts.Length != 6) return null;
        try
        {
            var command = new CatalogCommand { Sequence = (int)CatalogNumber(parts[1], 1, Int32.MaxValue) };
            if (write)
            {
                command.FindSequence = (int)CatalogNumber(parts[2], 1, command.Sequence - 1);
                command.Index = (int)CatalogNumber(parts[3], 0, 19);
                command.Version = CatalogNumber(parts[4], 0, MaxRevision);
            }
            else
            {
                command.Offset = (int)CatalogNumber(parts[2], 0, Int32.MaxValue);
                if (command.Offset % 20 != 0) return null;
            }
            int start = parts.Length - 3;
            command.Labels = new CatalogLabels {
                Session = CatalogText(parts[start], true), Opponent = CatalogText(parts[start + 1], true),
                Goal = CatalogText(parts[start + 2], true)
            };
            return command;
        }
        catch (InvalidDataException) { return null; }
    }

    internal static string Integer(long n)
    {
        if (n < 0 || n > MaxSafe) throw new InvalidDataException();
        return n.ToString(CultureInfo.InvariantCulture);
    }

    // Only the native controller can supply the request body. Never relay page text.
    internal static byte[] LibraryRequest(string op, string id, StatusReply status, string body)
    {
        // Keep the original four-column response strict. The internal find
        // selector chooses the richer decoder, but uses library.query on wire.
        if (op == "find") op = "query";
        if (!status.Ok || !Regex.IsMatch(status.ArchiveId, @"\A[0-9a-f]{32}\z") ||
            !Regex.IsMatch(id, @"\A[0-9a-f]{32}\z") ||
            !Regex.IsMatch(op, @"\A(prepare|query|annotate|import|progress|cancel|inspect|verify|locate|relink)\z") ||
            (op == "inspect" && (status.Revision > MaxRevision ||
                !Regex.IsMatch(body, @"\A\{""fingerprint"":""[0-9a-f]{64}""\}\z"))) ||
            !Regex.IsMatch(body, @"\A\{[\x20-\x7e]*\}\z"))
            throw new InvalidDataException();
        string text = "{\"v\":1,\"op\":\"library." + op + "\",\"id\":\"" + id +
            "\",\"archive\":\"" + status.ArchiveId + "\",\"rev\":" + Integer(status.Revision) +
            ",\"body\":" + body + "}\n";
        if (text.Length > 65537) throw new InvalidDataException();
        return Encoding.ASCII.GetBytes(text);
    }

    internal static string SelectionBody(string file, string fingerprint = null)
    {
        // This is the host-to-core envelope boundary. Never resolve, normalize
        // or ask the filesystem about an untrusted picker result here.
        if (file == null || file.Length >= 32768 || !Regex.IsMatch(file, @"\A[A-Za-z]:\\"))
            throw new InvalidDataException();
        var invalid = Path.GetInvalidFileNameChars();
        foreach (string part in file.Substring(3).Split('\\'))
        {
            if (part.Length == 0 || part.Length > 255 || part.IndexOfAny(invalid) != -1 ||
                part.EndsWith(" ", StringComparison.Ordinal) || part.EndsWith(".", StringComparison.Ordinal) ||
                Regex.IsMatch(part, @"[\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]") ||
                Regex.IsMatch(part.Split('.')[0].TrimEnd(' '),
                    @"\A(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])\z",
                    RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
                throw new InvalidDataException();
        }
        string encoded;
        try { encoded = Convert.ToBase64String(StrictUtf8.GetBytes(file)); }
        catch (EncoderFallbackException) { throw new InvalidDataException(); }
        if (encoded.Length > 43700) throw new InvalidDataException();
        if (fingerprint != null && !Regex.IsMatch(fingerprint, @"\A[0-9a-f]{64}\z")) throw new InvalidDataException();
        return "{\"path\":\"" + encoded + "\"" +
            (fingerprint == null ? "" : ",\"fingerprint\":\"" + fingerprint + "\"") + "}";
    }

    internal static LibraryReply ReadLibrary(Stream stream, string id, string op)
    {
        return new StatusReader(ReadLine(stream)).Library(id, op);
    }

    // JSON sent to the browser is reconstructed from validated typed values.
    internal static string FilenameJson(string name)
    {
        var result = new StringBuilder("\"");
        foreach (char c in name)
        {
            result.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture));
        }
        return result.Append('"').ToString();
    }

    internal static bool SourceProgress(LibraryReply reply, string op)
    {
        if (reply.Phase == "hash") return reply.Total > 0;
        return reply.Total == 0 && reply.Done == 0 && (reply.Phase == "waiting" ||
            (op == "inspect" && reply.Phase == "probe") ||
            (op == "relink" && (reply.Phase == "probe" || reply.Phase == "retry" || reply.Phase == "commit")));
    }

    sealed partial class StatusReader
    {
        string Name()
        {
            try
            {
                string text = Token(1536);
                byte[] bytes = Convert.FromBase64String(text);
                string name = StrictUtf8.GetString(bytes);
                if (name.Length < 1 || name.Length > 255 || text != Convert.ToBase64String(bytes) ||
                    name.EndsWith(".", StringComparison.Ordinal) || name.EndsWith(" ", StringComparison.Ordinal) ||
                    Regex.IsMatch(name, @"[\x7f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]") ||
                    name.IndexOfAny(Path.GetInvalidFileNameChars()) != -1)
                    throw new InvalidDataException();
                return name;
            }
            catch (FormatException) { throw new InvalidDataException(); }
            catch (DecoderFallbackException) { throw new InvalidDataException(); }
        }

        string Choice(params string[] options)
        {
            string value = Token();
            if (Array.IndexOf(options, value) < 0) throw new InvalidDataException();
            return value;
        }

        void RowField(LibraryRow row, string key)
        {
            switch (key)
            {
                case "name": row.Name = Name(); break;
                case "size":
                    row.Size = Number(MaxSafe);
                    if (row.Size == 0) throw new InvalidDataException();
                    break;
                case "fingerprint":
                    row.Fingerprint = Token();
                    if (!Regex.IsMatch(row.Fingerprint, @"\A[0-9a-f]{64}\z")) throw new InvalidDataException();
                    break;
                case "mode": row.Mode = Choice("managed", "reference"); break;
                default: throw new InvalidDataException();
            }
        }

        CatalogLabels Labels()
        {
            var labels = new CatalogLabels();
            var fields = Fields(delegate(string key)
            {
                string text = CatalogText(Token(428), false);
                switch (key)
                {
                    case "session": labels.Session = text; break;
                    case "opponent": labels.Opponent = text; break;
                    case "goal": labels.Goal = text; break;
                    default: throw new InvalidDataException();
                }
            });
            if (fields.Count != 3) throw new InvalidDataException();
            return labels;
        }

        void CatalogField(LibraryRow row, string key)
        {
            switch (key)
            {
                case "version": row.Version = Number(MaxRevision); break;
                case "labels": row.Labels = Labels(); break;
                case "prior":
                    if (Take('n')) NeedLiteral("ull");
                    else row.Prior = Labels();
                    break;
                default: RowField(row, key); break;
            }
        }

        void Rows(LibraryReply reply, bool catalog)
        {
            var seen = new HashSet<string>();
            Need('[');
            if (Take(']')) return;
            do
            {
                var row = new LibraryRow();
                if (reply.Rows.Count >= 20) throw new InvalidDataException();
                if (catalog)
                {
                    if (Fields(k => CatalogField(row, k)).Count != 7 ||
                        (row.Prior == null) != (row.Version == 0) ||
                        (row.Prior == null ? !row.Labels.Empty : row.Labels.Same(row.Prior)))
                        throw new InvalidDataException();
                }
                else if (Fields(k => RowField(row, k)).Count != 4) throw new InvalidDataException();
                if (!seen.Add(row.Fingerprint)) throw new InvalidDataException();
                reply.Rows.Add(row);
            } while (Take(','));
            Need(']');
        }

        void Result(LibraryReply reply, string op)
        {
            var keys = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "state":
                        reply.State = Choice("running","added","duplicate","cancelled","verified","relinked","inspected");
                        break;
                    case "phase":
                        reply.Phase = Choice("waiting","probe","copy","hash","verify","retry","commit");
                        break;
                    case "free": reply.Free = Number(MaxSafe); break;
                    case "copyBytes": reply.CopyBytes = Number(MaxSafe); break;
                    case "done": reply.Done = Number(MaxSafe); break;
                    case "total": reply.Total = Number(MaxSafe); break;
                    case "recordings": reply.Count = (int)Number(Int32.MaxValue); break;
                    case "offset": reply.Offset = (int)Number(Int32.MaxValue); break;
                    case "rows": Rows(reply, op == "find"); break;
                    case "matched": reply.Matched = (int)Number(Int32.MaxValue); break;
                    case "version": reply.Version = Number(MaxRevision); break;
                    case "codec": reply.Codec = Choice("h264", "hevc"); break;
                    case "width": reply.Width = Number(8192); break;
                    case "height": reply.Height = Number(8192); break;
                    case "rotation": reply.Rotation = Choice("0", "90", "180", "270", "unknown"); break;
                    case "frames": reply.Frames = Number(20000000); break;
                    case "stream": reply.Stream = Number(31); break;
                    case "durationMs": reply.DurationMs = Number(MaxSafe); break;
                    default: RowField(reply, key); break;
                }
            });
            bool valid, poll = op == "progress" || op == "cancel";
            if (op == "prepare" || op == "locate")
                valid = keys.SetEquals(new[] { "name", "size", "free", "copyBytes" }) &&
                    (op == "locate" ? reply.CopyBytes == 0 : reply.CopyBytes <= reply.Size);
            else if (op == "query")
                valid = keys.SetEquals(new[] { "rows", "recordings", "offset" }) &&
                    reply.Offset % 20 == 0 &&
                    reply.Rows.Count == Math.Min(20, Math.Max(0, reply.Count-reply.Offset));
            else if (op == "find")
                valid = keys.SetEquals(new[] { "rows", "recordings", "matched", "offset" }) &&
                    reply.Matched <= reply.Count && reply.Offset % 20 == 0 &&
                    reply.Rows.Count == Math.Min(20, Math.Max(0, reply.Matched-reply.Offset));
            else if (op == "annotate")
                valid = keys.SetEquals(new[] { "recordings", "fingerprint", "version" }) &&
                    reply.Count > 0 && reply.Version > 0;
            else if (op != "import" && op != "verify" && op != "relink" && op != "inspect" && !poll)
                valid = false;
            else if (reply.State == "running")
                valid = keys.SetEquals(new[] { "state", "phase", "done", "total" }) && reply.Done <= reply.Total
                    && (op == "import" || poll || SourceProgress(reply, op));
            // Inspection always starts a new read. Only polls can finish it.
            else if (op == "inspect")
                valid = false;
            else if (reply.State == "inspected")
                valid = poll && keys.SetEquals(new[] { "state", "mode", "fingerprint", "recordings",
                    "codec", "width", "height", "rotation", "frames", "stream", "durationMs" }) &&
                    reply.Count > 0 && reply.Width > 0 && reply.Height > 0 &&
                    reply.Width * reply.Height <= 8192 * 4320 && reply.Frames > 0;
            else if (reply.State == "cancelled")
                valid = keys.SetEquals(new[] { "state" });
            else
            {
                valid = keys.SetEquals(new[] { "state", "mode", "fingerprint", "recordings" }) &&
                    reply.Count > 0 && (
                        ((op == "import" || poll) && (reply.State == "added" || reply.State == "duplicate")) ||
                        (reply.Mode == "reference" && (
                            ((op == "verify" || poll) && reply.State == "verified") ||
                            ((op == "relink" || poll) && reply.State == "relinked"))));
            }
            if (!valid) throw new InvalidDataException();
        }

        internal LibraryReply Library(string id, string op)
        {
            var reply = new LibraryReply();
            bool ok = false, retry = false;
            string code = "";
            var top = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "id": if (Token() != id) throw new InvalidDataException(); break;
                    case "ok": ok = Flag(); break;
                    case "rev": reply.Revision = Number(MaxSafe); break;
                    case "result": Result(reply, op); break;
                    case "error":
                        code = Choice("INVALID","STALE","CONFLICT","BUSY","NO_SPACE","MISSING","DENIED","UNAVAILABLE");
                        break;
                    case "hint":
                        reply.Hint = Choice("busy","space","missing","denied","format","changed","expired",
                            "archive","stale","conflict","tool","timeout","invalid","partial","origin","unverified");
                        break;
                    case "retry": retry = Flag(); break;
                    default: throw new InvalidDataException();
                }
            });
            WhiteSpace();
            if (pos != wire.Length) throw new InvalidDataException();
            if (ok)
            {
                if (!top.SetEquals(new[] { "id","ok","rev","result" })) throw new InvalidDataException();
                if (reply.Revision > MaxRevision && (op == "inspect" || op == "verify" || op == "locate" ||
                    op == "relink" || reply.State == "inspected" || reply.State == "verified" ||
                    reply.State == "relinked")) throw new InvalidDataException();
                if (op == "annotate" && reply.Version != reply.Revision) throw new InvalidDataException();
                if (op == "find" && (reply.Revision > MaxRevision || reply.Rows.Exists(row => row.Version > reply.Revision)))
                    throw new InvalidDataException();
            }
            else
            {
                if (!top.SetEquals(new[] { "id","ok","error","retry","hint" }) ||
                    (retry && (code == "DENIED" || code == "INVALID" || code == "CONFLICT")) ||
                    (!retry && (code == "BUSY" || code == "NO_SPACE" || code == "STALE" || code == "MISSING")))
                    throw new InvalidDataException();
                if (reply.Hint == "origin" && (!retry || (code != "MISSING" && code != "UNAVAILABLE") ||
                    (op != "inspect" && op != "verify" && op != "progress" && op != "cancel")))
                    throw new InvalidDataException();
                if (reply.Hint == "unverified" && (!retry || code != "UNAVAILABLE" ||
                    (op != "prepare" && op != "import" && op != "progress" && op != "cancel")))
                    throw new InvalidDataException();
                reply.State = "failed";
            }
            return reply;
        }
    }
}
