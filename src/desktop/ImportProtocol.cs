using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

internal class LibraryRow
{
    internal string Name = "", Mode = "", Fingerprint = "";
    internal long Size;
}

internal sealed class LibraryReply : LibraryRow
{
    internal string Hint = "", State = "", Phase = "";
    internal long Free, CopyBytes, Done, Total, Revision;
    internal int Count, Offset;
    internal readonly List<LibraryRow> Rows = new List<LibraryRow>();
}

internal static partial class DesktopProtocol
{
    const long MaxSafe = 9007199254740991L;
    static readonly Encoding StrictUtf8 = new UTF8Encoding(false, true);

    internal static bool LibraryAction(string message)
    {
        switch (message)
        {
            case "library.pick": case "library.cancel":
            case "library.import:managed": case "library.import:reference":
            case "library.prev": case "library.next": return true;
            default: return false;
        }
    }

    internal static string Integer(long n)
    {
        if (n < 0 || n > MaxSafe) throw new InvalidDataException();
        return n.ToString(CultureInfo.InvariantCulture);
    }

    // Only the native controller can supply the request body. Never relay page text.
    internal static byte[] LibraryRequest(string op, string id, StatusReply status, string body)
    {
        if (!status.Ok || !Regex.IsMatch(status.ArchiveId, @"\A[0-9a-f]{32}\z") ||
            !Regex.IsMatch(id, @"\A[0-9a-f]{32}\z") ||
            !Regex.IsMatch(op, @"\A(prepare|query|import|progress|cancel)\z") ||
            !Regex.IsMatch(body, @"\A\{[\x20-\x7e]*\}\z"))
            throw new InvalidDataException();
        string text = "{\"v\":1,\"op\":\"library." + op + "\",\"id\":\"" + id +
            "\",\"archive\":\"" + status.ArchiveId + "\",\"rev\":" + Integer(status.Revision) +
            ",\"body\":" + body + "}\n";
        if (text.Length > 65537) throw new InvalidDataException();
        return Encoding.ASCII.GetBytes(text);
    }

    internal static string SelectionBody(string file)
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
        return "{\"path\":\"" + encoded + "\"}";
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

        void Rows(LibraryReply reply)
        {
            var seen = new HashSet<string>();
            Need('[');
            if (Take(']')) return;
            do
            {
                var row = new LibraryRow();
                if (reply.Rows.Count >= 20 || Fields(k => RowField(row, k)).Count != 4 ||
                    !seen.Add(row.Fingerprint)) throw new InvalidDataException();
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
                    case "state": reply.State = Choice("running","added","duplicate","cancelled"); break;
                    case "phase":
                        reply.Phase = Choice("waiting","probe","copy","hash","verify","retry","commit");
                        break;
                    case "free": reply.Free = Number(MaxSafe); break;
                    case "copyBytes": reply.CopyBytes = Number(MaxSafe); break;
                    case "done": reply.Done = Number(MaxSafe); break;
                    case "total": reply.Total = Number(MaxSafe); break;
                    case "recordings": reply.Count = (int)Number(Int32.MaxValue); break;
                    case "offset": reply.Offset = (int)Number(Int32.MaxValue); break;
                    case "rows": Rows(reply); break;
                    default: RowField(reply, key); break;
                }
            });
            bool valid;
            if (op == "prepare")
                valid = keys.SetEquals(new[] { "name", "size", "free", "copyBytes" }) &&
                    reply.CopyBytes <= reply.Size;
            else if (op == "query")
                valid = keys.SetEquals(new[] { "rows", "recordings", "offset" }) &&
                    reply.Offset % 20 == 0 &&
                    reply.Rows.Count == Math.Min(20, Math.Max(0, reply.Count-reply.Offset));
            else if (reply.State == "running")
                valid = keys.SetEquals(new[] { "state", "phase", "done", "total" }) && reply.Done <= reply.Total;
            else if (reply.State == "cancelled")
                valid = keys.SetEquals(new[] { "state" });
            else
                valid = keys.SetEquals(new[] { "state", "mode", "fingerprint", "recordings" })
                    && reply.Count > 0;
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
                            "archive","stale","conflict","tool","timeout","invalid","partial");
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
            }
            else
            {
                if (!top.SetEquals(new[] { "id","ok","error","retry","hint" }) ||
                    (retry && (code == "DENIED" || code == "INVALID" || code == "CONFLICT")) ||
                    (!retry && (code == "BUSY" || code == "NO_SPACE" || code == "STALE" || code == "MISSING")))
                    throw new InvalidDataException();
                reply.State = "failed";
            }
            return reply;
        }
    }
}
