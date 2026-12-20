using System;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

internal sealed class QualityReceipt
{
    internal string State, Hint;
    internal long Revision;
    internal int Recordings;
}

// One confirmed operation. The same snapshot supplies the pending record,
// the initial request and any later lookup, even after the archive advances.
internal sealed class QualityWrite
{
    internal readonly string Id, ArchiveId, Fingerprint, Sample;
    internal readonly long Revision, Version, Restore;
    internal readonly int Recordings;
    internal readonly HistoryClip Clip;
    internal readonly bool Observed, Recovered;
    readonly string[] answers;
    internal string[] Answers { get { return (string[])answers.Clone(); } }

    internal QualityWrite(string id, StatusReply status, string fingerprint, HistoryClip clip,
                          long version, string[] answers, string sample, long restore)
        : this(id, status, fingerprint, clip, version, answers, sample, restore, false) { }

    QualityWrite(string id, StatusReply status, string fingerprint, HistoryClip clip,
                 long version, string[] answers, string sample, long restore, bool recovering)
    {
        DesktopProtocol.CheckQualityStatus(id, status, fingerprint, false);
        if (clip == null || answers == null || answers.Length != 4 ||
            version < 0 || version == 1 || version > status.Revision ||
            restore < 0 || restore == 1 || (restore != 0 && restore >= version))
            throw new InvalidDataException();
        Id = id;
        ArchiveId = status.ArchiveId;
        Revision = status.Revision;
        Recordings = status.RecordingCount;
        Recovered = recovering;
        Fingerprint = fingerprint;
        Clip = clip;
        Version = version;
        Sample = sample;
        Restore = restore;
        this.answers = (string[])answers.Clone();
        bool known = false, changed = false;
        foreach (string choice in this.answers)
        {
            switch (choice)
            {
                case "keep":
                    if (restore != 0) throw new InvalidDataException();
                    break;
                case "unknown": changed = true; break;
                case "good": case "adjust": known = changed = true; break;
                default: throw new InvalidDataException();
            }
        }
        bool motion = this.answers[3] == "good" || this.answers[3] == "adjust";
        if (!changed || (!known && (version == 0 || restore == 2)) || (motion && clip.Frames == 1) ||
            (restore != 0 ? sample != null : sample == id || !Regex.IsMatch(sample ?? "", @"\A[0-9a-f]{32}\z")))
            throw new InvalidDataException();
        Observed = restore == 0 && motion;
        // The recording and any referenced quality versions must already
        // have occupied distinct revisions. A withdrawn target has a parent.
        long priorChecks = restore != 0 ? (known ? 2 : 3) : (version == 0 ? 0 : 1);
        long maxRecordings = Revision - priorChecks;
        if (Recordings < 1 || Recordings > maxRecordings)
            throw new InvalidDataException();
    }

    internal byte[] Request(bool lookup)
    {
        string request = "{\"v\":1,\"op\":\"quality." + (lookup ? "lookup" : "save") +
            "\",\"id\":\"" + Id + "\",\"archive\":\"" + ArchiveId +
            "\",\"rev\":" + DesktopProtocol.Integer(Revision) +
            ",\"body\":{\"fingerprint\":\"" + Fingerprint + "\",\"clip\":" + Clip.Json() +
            ",\"version\":" + DesktopProtocol.Integer(Version) + ",\"answers\":{\"court\":\"" + answers[0] +
            "\",\"feet\":\"" + answers[1] + "\",\"far\":\"" + answers[2] + "\",\"shake\":\"" + answers[3] +
            "\"},\"observed\":" + (Observed ? "true" : "false") +
            ",\"sample\":" + (Sample == null ? "null" : "\"" + Sample + "\"") +
            ",\"restore\":" + DesktopProtocol.Integer(Restore) + "}}\n";
        return Encoding.ASCII.GetBytes(request);
    }

    internal static QualityWrite Recover(byte[] payload, string archiveId, int recordings)
    {
        // The original count is part of the local pending record, not the
        // v1 wire body. It must still match an older receipt after imports.
        var item = DesktopProtocol.ReadQualityRequest(payload, archiveId);
        var status = new StatusReply { Ok = true, ArchiveId = archiveId, Revision = item.Revision,
                                     RecordingCount = recordings };
        var write = new QualityWrite(item.Id, status, item.Fingerprint, item.Clip, item.Version,
                                     item.Answers, item.Sample, item.Restore, true);
        byte[] canonical = write.Request(false);
        if (canonical.Length != payload.Length) throw new InvalidDataException();
        for (int i = 0; i < canonical.Length; i++)
            if (canonical[i] != payload[i]) throw new InvalidDataException();
        return write;
    }

    internal QualityReceipt Read(Stream stream, bool lookup, StatusReply current)
    {
        // Exchange has already sent the command. Consume its line before
        // rejecting a stale binding so it cannot become the next reply.
        var receipt = DesktopProtocol.ReadQualityReceipt(stream, this, lookup);
        DesktopProtocol.CheckQualityStatus(Id, current, Fingerprint, lookup);
        if (current.ArchiveId != ArchiveId || current.Revision < Revision || current.RecordingCount < 1 ||
            current.RecordingCount < Recordings ||
            current.RecordingCount > Recordings + (current.Revision - Revision) ||
            (!lookup && (Recovered || current.Revision != Revision || current.RecordingCount != Recordings)))
            throw new InvalidDataException();
        // Only a reader can observe another writer advancing during lookup.
        if (receipt.State == "absent" && (receipt.Revision < current.Revision ||
            (!current.ReadOnly && receipt.Revision != current.Revision)))
            throw new InvalidDataException();
        if (receipt.State == "saved")
        {
            // A committed quality edit never imports a recording. Even on
            // restart, each extra recording requires a later revision.
            if (receipt.Revision != Revision + 1 || receipt.Recordings < 1 ||
                receipt.Recordings != Recordings ||
                receipt.Recordings > current.RecordingCount ||
                current.RecordingCount - receipt.Recordings > Math.Max(0L, current.Revision - receipt.Revision))
                throw new InvalidDataException();
        }
        return receipt;
    }
}

internal static partial class DesktopProtocol
{
    internal static void CheckQualityStatus(string id, StatusReply status, string fingerprint, bool lookup)
    {
        CheckHistory(id, status, fingerprint, 0);
        if (status.Revision < 1 || (!lookup && (status.ReadOnly || status.Revision == MaxRevision)))
            throw new InvalidDataException();
    }

    internal sealed class PendingQuality
    {
        internal string Id, Fingerprint, Sample;
        internal HistoryClip Clip;
        internal long Revision, Version, Restore;
        internal readonly string[] Answers = new string[4];
    }

    internal static PendingQuality ReadQualityRequest(byte[] payload, string archiveId)
    {
        // The largest canonical request is below 1 KiB. Require one complete
        // framed request before parsing any fields in the pending record.
        if (payload == null || payload.Length == 0 || payload.Length > 1024)
            throw new InvalidDataException();
        using (var stream = new MemoryStream(payload, false))
            return new StatusReader(ReadLine(stream)).QualityRequest(archiveId);
    }

    internal static QualityReceipt ReadQualityReceipt(Stream stream, QualityWrite write, bool lookup)
    {
        return new StatusReader(ReadLine(stream)).QualityReply(write, lookup);
    }

    sealed partial class StatusReader
    {
        internal PendingQuality QualityRequest(string archiveId)
        {
            var item = new PendingQuality();
            var fields = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "v": if (Number(1) != 1) throw new InvalidDataException(); break;
                    case "op": Choice("quality.save"); break;
                    case "id": item.Id = Token(32); break;
                    case "archive": if (Token(32) != archiveId) throw new InvalidDataException(); break;
                    case "rev": item.Revision = Number(MaxRevision); break;
                    case "body": QualityBody(item); break;
                    default: throw new InvalidDataException();
                }
            });
            if (fields.Count != 6 || pos != wire.Length) throw new InvalidDataException();
            return item;
        }

        void QualityBody(PendingQuality item)
        {
            var fields = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "fingerprint": item.Fingerprint = Token(); break;
                    case "clip": item.Clip = HistoryRange(); break;
                    case "version": item.Version = Number(MaxRevision); break;
                    case "answers":
                        var choices = Fields(delegate(string field)
                        {
                            int index = Array.IndexOf(HistoryRow.Keys, field);
                            if (index < 0) throw new InvalidDataException();
                            item.Answers[index] = Token(7);
                        });
                        if (choices.Count != item.Answers.Length) throw new InvalidDataException();
                        break;
                    // Derived from the answers and checked by canonical re-encoding.
                    case "observed": Flag(); break;
                    case "sample":
                        if (Take('n')) NeedLiteral("ull");
                        else item.Sample = Token(32);
                        break;
                    case "restore": item.Restore = Number(MaxRevision); break;
                    default: throw new InvalidDataException();
                }
            });
            if (fields.Count != 7) throw new InvalidDataException();
        }

        void QualityResult(QualityReceipt receipt, QualityWrite write, bool lookup)
        {
            var fields = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "state": receipt.State = Choice("saved", "absent"); break;
                    case "fingerprint": if (Token() != write.Fingerprint) throw new InvalidDataException(); break;
                    case "version": if (Number(MaxRevision) != write.Revision + 1) throw new InvalidDataException(); break;
                    case "recordings": receipt.Recordings = (int)Number(Int32.MaxValue); break;
                    default: throw new InvalidDataException();
                }
            });
            if (receipt.State == "saved" ? fields.Count != 4 :
                !lookup || !fields.SetEquals(new[] { "state", "fingerprint" }))
                throw new InvalidDataException();
        }

        internal QualityReceipt QualityReply(QualityWrite write, bool lookup)
        {
            var receipt = new QualityReceipt();
            bool ok = false, retry = false;
            string error = "";
            var top = Fields(delegate(string key)
            {
                switch (key)
                {
                    case "id": if (Token() != write.Id) throw new InvalidDataException(); break;
                    case "ok": ok = Flag(); break;
                    case "rev": receipt.Revision = Number(MaxRevision); break;
                    case "result": QualityResult(receipt, write, lookup); break;
                    case "error": error = Token(); break;
                    case "hint": receipt.Hint = Token(); break;
                    case "retry": retry = Flag(); break;
                    default: throw new InvalidDataException();
                }
            });
            WhiteSpace();
            if (pos != wire.Length) throw new InvalidDataException();
            if (ok && top.SetEquals(new[] { "id", "ok", "rev", "result" })) return receipt;
            bool expired = !lookup && write.Restore == 0 && error == "DENIED" && receipt.Hint == "expired" && !retry;
            if (ok || !top.SetEquals(new[] { "id", "ok", "error", "retry", "hint" }) ||
                (lookup && error == "STALE") || (!expired && !HistoryError(error, receipt.Hint, retry)))
                throw new InvalidDataException();
            receipt.State = "failed";
            return receipt;
        }
    }
}
