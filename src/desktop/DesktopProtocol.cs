using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

internal sealed class StatusReply
{
    internal string Json;
    internal bool Ok;
    internal string ArchiveId;
    internal bool ReadOnly;
    internal int RecordingCount;
    internal long Revision;
}

// Closed, typed snapshot. Never forward raw policy strings to the page.
internal sealed class PrivacySnapshot
{
    internal bool Enabled, CanRelax, Pending, Saved;
    internal long Generation;
    internal string Notice;

    internal static PrivacySnapshot Fault(long generation)
    {
        return new PrivacySnapshot { Enabled = true, Generation = generation, Notice = "failed" };
    }

    internal bool SameState(PrivacySnapshot other)
    {
        return other != null && Generation == other.Generation && Enabled == other.Enabled &&
               CanRelax == other.CanRelax && Pending == other.Pending && Saved == other.Saved;
    }

    static string Toggle(bool value) { return value ? "true" : "false"; }

    internal string Json
    {
        get
        {
            return "{\"type\":\"privacy\",\"enabled\":" + Toggle(Enabled) +
                   ",\"generation\":" + Generation.ToString(CultureInfo.InvariantCulture) +
                   ",\"canRelax\":" + Toggle(CanRelax) + ",\"pending\":" + Toggle(Pending) +
                   ",\"saved\":" + Toggle(Saved) + ",\"notice\":\"" + Notice + "\"}";
        }
    }
}

// The page sends fixed commands and bounded catalog fields. The host owns
// operation IDs, archive identity, file selection and recording fingerprints.
internal static partial class DesktopProtocol
{
    internal const string Origin = "https://studio.invalid/";
    const int Limit = 1024 * 1024;

    internal static bool Accepts(string source, string current, string message)
    {
        return source == Origin && current == Origin &&
               (message == "archive.status" || message == "ui.ready" ||
                LibraryAction(message) || message == "privacy.inspect" || message == "privacy.set:on" || message == "privacy.set:off");
    }

    internal static bool AllowedDuringRequest(string message, bool sourceRunning)
    {
        // Let the busy controller reject history immediately without a second pipe reader.
        if (HistoryAction(message) != null) return true;
        if (!sourceRunning)
        {
            // During prepare/import the controller can reject an early
            // inspection with busy without consuming the active selection.
            var source = SourceAction(message);
            return message == "library.cancel" || (source != null && source.Operation == "inspect");
        }
        // The source worker owns the pipe. Its controller can record a stop
        // or return busy to a page that's already timed out, never start I/O.
        return message == "library.pick" || message == "library.prev" || message == "library.next" ||
            SourceAction(message) != null || CatalogAction(message) != null;
    }

    internal static PrivacySnapshot Protection(string json)
    {
        if (String.IsNullOrEmpty(json) || json.Length > 512) throw new InvalidDataException();
        return new StatusReader(json).Protection();
    }

    internal static string Asset(string method, string url)
    {
        if (method != "GET") return null;
        if (url == Origin) return "index.html";
        if (url == Origin + "app.css") return "app.css";
        if (url == Origin + "app.js") return "app.js";
        return null;
    }

    internal static byte[] Request(string id)
    {
        if (!Regex.IsMatch(id, @"\A[a-zA-Z0-9_-]{1,64}\z")) throw new InvalidDataException();
        return Encoding.ASCII.GetBytes("{\"v\":1,\"op\":\"archive.status\",\"id\":\"" + id +
                                       "\",\"archive\":null,\"rev\":null,\"body\":{}}\n");
    }

    // A single outstanding request permits exactly one reply. Read bytes
    // before decoding to enforce a hard memory bound even without a newline.
    internal static StatusReply Read(Stream output, string id)
    {
        return new StatusReader(ReadLine(output)).Parse(id);
    }

    static string ReadLine(Stream output)
    {
        // Read straight into our line buffer. MemoryStream can discard an
        // uncleared backing array as it grows. Keep the original read size
        // even at a split CRLF so trailing bytes in that read are rejected.
        const int Chunk = 4096;
        var line = new byte[Chunk];
        int size = 0;
        try
        {
            for (;;)
            {
                if (line.Length - size < Chunk)
                {
                    var prior = line;
                    try
                    {
                        line = new byte[Math.Min(prior.Length * 2, Limit + 1 + Chunk)];
                        Buffer.BlockCopy(prior, 0, line, 0, size);
                    }
                    finally { Array.Clear(prior, 0, prior.Length); }
                }
                int n = output.Read(line, size, Chunk);
                if (n <= 0 || n > Chunk) throw new InvalidDataException();
                int lf = Array.IndexOf(line, (byte)10, size, n);
                if (lf >= 0 && lf != size + n - 1) throw new InvalidDataException();
                size += lf >= 0 ? n - 1 : n;
                // A CR may introduce a split CRLF terminator. Any other
                // extra byte is already conclusive, even on a live pipe.
                if (size > Limit + 1 || (size == Limit + 1 && line[Limit] != 13))
                    throw new InvalidDataException();
                if (lf < 0) continue;
                if (size > 0 && line[size-1] == 13) size--;
                if (size > Limit) throw new InvalidDataException();
                // The bootstrap schema contains only printable ASCII tokens.
                // Reject control bytes, BOM and non-ASCII rather than replacing them.
                for (int i = 0; i < size; ++i)
                    if ((line[i] < 32 && line[i] != 9) || line[i] > 126) throw new InvalidDataException();
                return Encoding.ASCII.GetString(line, 0, size);
            }
        }
        // A failing Read may have written past the last known length.
        finally { Array.Clear(line, 0, line.Length); }
    }

    // Deliberately limited to the bootstrap schema. No deserialization of
    // arbitrary objects, duplicate-key folding, coercion or unlimited recursion.
    sealed partial class StatusReader
    {
        readonly string wire;
        int pos;
        internal StatusReader(string text) { wire = text; }

        void WhiteSpace()
        {
            while (pos < wire.Length && (wire[pos] == ' ' || wire[pos] == '\t')) pos++;
        }

        bool Take(char mark)
        {
            WhiteSpace();
            if (pos >= wire.Length || wire[pos] != mark) return false;
            pos++;
            return true;
        }

        void Need(char mark)
        {
            if (!Take(mark)) throw new InvalidDataException();
        }

        string Token(int limit = 64)
        {
            Need('"');
            int start = pos;
            while (pos < wire.Length && wire[pos] != '"')
            {
                char c = wire[pos++];
                if (c == '\\' || c < 32 || pos - start > limit) throw new InvalidDataException();
            }
            string value = wire.Substring(start, pos - start);
            Need('"');
            return value;
        }

        bool Flag()
        {
            if (Take('t')) { NeedLiteral("rue"); return true; }
            Need('f'); NeedLiteral("alse"); return false;
        }

        void NeedLiteral(string tail)
        {
            foreach (char c in tail)
                if (pos >= wire.Length || wire[pos++] != c) throw new InvalidDataException();
        }

        long Number(long max)
        {
            if (Take('0')) return 0;
            int start = pos;
            while (pos < wire.Length && wire[pos] >= '0' && wire[pos] <= '9') pos++;
            long value;
            if (pos - start > 16 || !Int64.TryParse(wire.Substring(start, pos-start),
                NumberStyles.None, CultureInfo.InvariantCulture, out value) || value > max)
                throw new InvalidDataException();
            return value;
        }

        HashSet<string> Fields(Action<string> set)
        {
            Need('{');
            var keys = new HashSet<string>(StringComparer.Ordinal);
            do
            {
                string key = Token();
                if (!keys.Add(key)) throw new InvalidDataException();
                Need(':');
                set(key);
            } while (Take(','));
            Need('}');
            return keys;
        }

        internal PrivacySnapshot Protection()
        {
            var state = new PrivacySnapshot();
            var keys = Fields(delegate(string key) {
                switch (key)
                {
                    case "type": if (Token() != "privacy") throw new InvalidDataException(); break;
                    case "enabled": state.Enabled = Flag(); break;
                    case "canRelax": state.CanRelax = Flag(); break;
                    case "generation": state.Generation = Number(9007199254740991L); break;
                    case "pending": state.Pending = Flag(); break;
                    case "saved": state.Saved = Flag(); break;
                    case "notice":
                        state.Notice = Token();
                        switch (state.Notice)
                        {
                            case "ready": case "denied": case "cancelled":
                            case "changed": case "failed": break;
                            default: throw new InvalidDataException();
                        }
                        break;
                    default: throw new InvalidDataException();
                }
            });
            WhiteSpace();
            if (keys.Count != 7 || pos != wire.Length ||
                (state.CanRelax && (!state.Enabled || !state.Saved || state.Pending || state.Notice == "failed")) ||
                (!state.Enabled && (!state.Saved || state.Pending || state.Notice == "failed")))
                throw new InvalidDataException();
            return state;
        }

        internal StatusReply Parse(string id)
        {
            var reply = new StatusReply();
            string error = "", hint = "";
            bool retry = false;
            var top = Fields(delegate(string key) {
                switch (key)
                {
                    case "id": if (Token() != id) throw new InvalidDataException(); break;
                    case "ok": reply.Ok = Flag(); break;
                    case "rev": reply.Revision = Number(9007199254740991L); break;
                    case "result":
                        var keys = Fields(delegate(string field) {
                            switch (field)
                            {
                                case "archive":
                                    reply.ArchiveId = Token();
                                    if (!Regex.IsMatch(reply.ArchiveId, @"\A[0-9a-f]{32}\z"))
                                        throw new InvalidDataException();
                                    break;
                                case "recordings": reply.RecordingCount = (int)Number(Int32.MaxValue); break;
                                case "readOnly": reply.ReadOnly = Flag(); break;
                                default: throw new InvalidDataException();
                            }
                        });
                        if (keys.Count != 3) throw new InvalidDataException();
                        break;
                    case "error": error = Token(); break;
                    case "hint": hint = Token(); break;
                    case "retry": retry = Flag(); break;
                    default: throw new InvalidDataException();
                }
            });
            WhiteSpace();
            if (pos != wire.Length) throw new InvalidDataException();
            if (reply.Ok)
            {
                if (!top.SetEquals(new[] { "id", "ok", "rev", "result" })) throw new InvalidDataException();
            }
            else
            {
                if (!top.SetEquals(new[] { "id", "ok", "error", "retry", "hint" }) ||
                    !((error == "BUSY" && hint == "busy" && retry) ||
                      (error == "NO_SPACE" && hint == "space" && retry) ||
                      (error == "DENIED" && hint == "denied" && !retry) ||
                      (error == "UNAVAILABLE" && hint == "archive" && !retry)))
                    throw new InvalidDataException();
            }
            reply.Json = wire;
            return reply;
        }
    }
}
