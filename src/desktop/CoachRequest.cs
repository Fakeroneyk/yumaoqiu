using System;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

// A connection test is the only request type available in M0. This object
// cannot resolve names, connect, or grant permission. A future adapter must
// separately verify its resolver, address, certificate and service identity.
internal sealed class CoachRequest
{
    internal readonly string ArchiveId, Snapshot, Model, Endpoint, Purpose, Summary, Binding;
    internal readonly long Configuration, Credential;
    readonly byte[] body;

    static bool Hex(string text, int length)
    {
        return text != null && text.Length == length &&
               Regex.IsMatch(text, @"\A[0-9a-f]+\z", RegexOptions.CultureInvariant);
    }

    static string NormalizeTarget(string raw)
    {
        if (String.IsNullOrEmpty(raw) || raw.Length > 250 ||
            !Regex.IsMatch(raw, @"\A[A-Za-z0-9.:/_-]+\z") ||
            !raw.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
            throw new ArgumentException("TARGET");

        // Validate the original spelling before a URI parser can remove dot
        // segments, unescape a separator, or normalize a numerical address.
        var address = raw.Substring(8);
        if (SensitiveSegment(address)) throw new ArgumentException("TARGET");
        int slash = address.IndexOf('/');
        string authority = slash < 0 ? address : address.Substring(0, slash);
        string[] parts = authority.Split(':');
        if (parts.Length > 2) throw new ArgumentException("TARGET");
        string hostname = parts[0].ToLowerInvariant();
        string[] labels = hostname.Split('.');
        if (labels.Length < 2 || !Regex.IsMatch(labels[labels.Length-1], @"\A[a-z]{2,63}\z"))
            throw new ArgumentException("TARGET");
        foreach (string label in labels)
        {
            if (!Regex.IsMatch(label, @"\A[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\z") ||
                SensitiveSegment(label) || Regex.IsMatch(label, @"\A[0-9a-f]{32,63}\z") ||
                label.StartsWith("xn--", StringComparison.Ordinal) ||
                label == "localhost" || label == "localdomain")
                throw new ArgumentException("TARGET");
        }
        switch (labels[labels.Length-1])
        {
            case "internal": case "local": case "lan": case "localhost":
            case "corp": case "home": case "arpa": case "intranet":
                throw new ArgumentException("TARGET");
        }
        int port = 443;
        if (parts.Length == 2 && (!Regex.IsMatch(parts[1], @"\A[1-9][0-9]{0,4}\z") ||
            !Int32.TryParse(parts[1],NumberStyles.None,CultureInfo.InvariantCulture,out port) ||
            port > 65535))
            throw new ArgumentException("TARGET");

        const string api = "/chat/completions";
        string path = slash < 0 ? "" : address.Substring(slash);
        if (path.EndsWith("/",StringComparison.Ordinal)) path = path.Substring(0,path.Length-1);
        if (path.EndsWith(api,StringComparison.Ordinal)) path = path.Substring(0,path.Length-api.Length);
        if (path.Length > 0)
        {
            if (path.IndexOf(api,StringComparison.OrdinalIgnoreCase) >= 0)
                throw new ArgumentException("TARGET");
            foreach (string segment in path.Substring(1).Split('/'))
                if (SensitiveSegment(segment) || !Regex.IsMatch(segment,@"\A[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,63}\z"))
                    throw new ArgumentException("TARGET");
        }

        string canonical = "https://" + hostname + (port == 443 ? "" : ":" + parts[1]) + path + api;
        Uri parsed;
        if (canonical.Length > 250 || !Uri.TryCreate(canonical,UriKind.Absolute,out parsed) ||
            parsed.HostNameType != UriHostNameType.Dns || parsed.Host != hostname ||
            parsed.Port != port || parsed.AbsoluteUri != canonical || parsed.IsLoopback)
            throw new ArgumentException("TARGET");
        return canonical;
    }

    // Guard against accidental pastes into trusted configuration fields.
    // This is not an identity check. An actual adapter still has to match a
    // verified service and model inventory before it may receive any bytes.
    static bool SensitiveSegment(string value)
    {
        const RegexOptions options = RegexOptions.CultureInvariant | RegexOptions.IgnoreCase;
        return Regex.IsMatch(value,
            @"(?:\A|[^a-z0-9])(?:sk[-_]|gh[pousr]_|github_pat_|hf_|akia|aiza|eyJ[a-z0-9_-]+\.|(?:api[-_]?key|secret|access[-_]?token|token|bearer)[-_.:/+])",
            options) ||
            Regex.IsMatch(value,@"(?:\A|[^a-f0-9])(?:[0-9a-f]{32}|[0-9a-f]{64})(?:\z|[^a-f0-9])", options) ||
            Regex.IsMatch(value,
                @"\.(?:mp4|m4v|mkv|mov|avi|webm|m2ts|mts|rlp|json|db|sqlite3?|pem|key|env|pfx|txt|log|zip|wav|mp3|png|jpe?g)\z",
                options);
    }

    static bool ApprovedModelSyntax(string name)
    {
        // Check both the original identifier and its parts. Splitting
        // first would hide a credential label followed by a delimiter.
        if (String.IsNullOrEmpty(name) || name.Length > 101 || SensitiveSegment(name) ||
            Regex.IsMatch(name, @"(?:\A|[^a-z0-9])cloud(?:\z|[^a-z0-9])",
                          RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
            return false;
        // Optional namespace, model identifier and optional version tag.
        // Separators cannot be chained to express drives, paths or URLs.
        string[] tagged = name.Split(':');
        if (tagged.Length > 2 ||
            (tagged.Length == 2 && (tagged[0].Length <= 1 || tagged[1].Contains("/") ||
             tagged[0].Equals("file",StringComparison.OrdinalIgnoreCase)))) return false;
        if (tagged[0].Split('/').Length > 2) return false;
        foreach (string part in name.Split('/',':'))
        {
            if (!Regex.IsMatch(part, @"\A[A-Za-z0-9][A-Za-z0-9_.+-]*\z") ||
                part.Contains("..") || part.EndsWith(".",StringComparison.Ordinal) ||
                SensitiveSegment(part)) return false;
        }
        return true;
    }

    internal static CoachRequest Probe(string archiveId, string snapshot, long configuration,
        long credential, string target, string model, bool proxy, bool redirect)
    {
        if (!Hex(archiveId,32) || !Hex(snapshot,64) || configuration < 0 || credential < 0)
            throw new ArgumentException("CONTEXT");
        if (proxy || redirect || !ApprovedModelSyntax(model))
            throw new ArgumentException("SERVICE");
        return new CoachRequest(archiveId, snapshot, configuration, credential, NormalizeTarget(target), model);
    }

    CoachRequest(string archive, string snapshot, long configuration, long credential,
                 string endpoint, string model)
    {
        ArchiveId = archive;
        Snapshot = snapshot;
        Configuration = configuration;
        Credential = credential;
        Endpoint = endpoint;
        Model = model;
        Purpose = "连接测试";
        Summary = ProbeSummary.Format(1,1,new[]{NetOutcome.Short,NetOutcome.Over});
        // The model alphabet excludes JSON delimiters. All content comes
        // from a closed dictionary and invariant nonnegative counters.
        body = Encoding.UTF8.GetBytes("{\"model\":\"" + Model +
            "\",\"stream\":false,\"max_tokens\":128,\"messages\":[{\"role\":\"user\",\"content\":\"" +
            Summary + "\"}]}");
        Binding = ComputeBinding();
    }

    internal byte[] CopyBody() { return (byte[])body.Clone(); }

    internal bool VerifyBinding()
    {
        return body != null && body.Length <= 2048 &&
               String.Equals(Binding, ComputeBinding(), StringComparison.Ordinal);
    }

    // Length-framed fields separate the immutable, local-only origin of
    // facts from the actual bytes a future adapter would submit.
    string ComputeBinding()
    {
        using (var frames = new MemoryStream())
        using (var writer = new BinaryWriter(frames,Encoding.UTF8))
        using (var hash = SHA256.Create())
        {
            writer.Write("RallyLens.Coach.1");
            writer.Write(Purpose);
            writer.Write(ArchiveId);
            writer.Write(Snapshot);
            writer.Write(Configuration);
            writer.Write(Credential);
            writer.Write(Endpoint);
            writer.Write(Model);
            writer.Write(Summary);
            writer.Write(body.Length);
            writer.Write(body);
            writer.Flush();
            return BitConverter.ToString(hash.ComputeHash(frames.ToArray())).Replace("-","").ToLowerInvariant();
        }
    }
}

// There is no free-text or personal-data field in this builder. These
// examples are explicitly synthetic and cannot be used to submit a review.
internal enum NetOutcome { Short, Over }

internal static class ProbeSummary
{
    internal static string Format(int successes, int misses, NetOutcome[] examples)
    {
        if (successes < 0 || misses < 0 || examples == null || examples.Length > 8)
            throw new ArgumentException("SUMMARY");
        var message = new StringBuilder("虚构连接测试。吊上网，按下一拍是否过网观察。");
        message.AppendFormat(CultureInfo.InvariantCulture, "已过网 {0} 次，未过网 {1} 次。", successes, misses);
        for (int i = 0; i < examples.Length; i++)
        {
            string outcome;
            switch (examples[i])
            {
                case NetOutcome.Over: successes--; outcome = "已过网"; break;
                case NetOutcome.Short: misses--; outcome = "未过网"; break;
                default: throw new ArgumentException("SUMMARY");
            }
            if (successes < 0 || misses < 0) throw new ArgumentException("SUMMARY");
            message.AppendFormat(CultureInfo.InvariantCulture,"E{0} {1}，局面与原因待核。",i+1,outcome);
        }
        return message.Append("仅提出一个复盘问题，关注对手触球时是否已经开始回动。").ToString();
    }
}
