using System;
using System.Globalization;
using System.IO;
using System.Text;

// Independently spell the v1 requests and replies. No desktop window or media.
internal static class QualityProtocolTests
{
    static readonly string Archive = new string('a', 32), Id = new string('b', 32),
        Sample = new string('c', 32), Fp = new string('d', 64);
    static readonly HistoryClip Clip = new HistoryClip(1, 0, 600000, 9000, 3);
    static readonly string[] Choices = { "good", "keep", "unknown", "adjust" };
    static readonly string[] Older = { "good", "unknown", "unknown", "adjust" };
    const long Max = 999999999999L;
    static int checks;

    static void Check(bool condition)
    {
        if (!condition) throw new Exception("check " + (checks + 1));
        checks++;
    }

    static void Reject(Action action)
    {
        try { action(); }
        catch (InvalidDataException) { checks++; return; }
        throw new Exception("accepted " + (checks + 1));
    }

    static StatusReply Status(long rev = 8, int count = 3, bool readOnly = false)
    {
        return new StatusReply { Ok = true, Revision = rev, RecordingCount = count,
                                 ArchiveId = Archive, ReadOnly = readOnly };
    }

    static QualityWrite Write()
    {
        return new QualityWrite(Id, Status(), Fp, Clip, 5, Choices, Sample, 0);
    }

    static string Expected(bool restore = false)
    {
        return "{\"v\":1,\"op\":\"quality.save\",\"id\":\"" + Id + "\",\"archive\":\"" + Archive +
            "\",\"rev\":8,\"body\":{\"fingerprint\":\"" + Fp + "\",\"clip\":{\"stream\":1," +
            "\"startTicks\":\"0\",\"stopTicks\":\"600000\",\"firstPts\":\"9000\",\"frames\":3}," +
            "\"version\":5,\"answers\":{\"court\":\"good\",\"feet\":\"" + (restore ? "unknown" : "keep") +
            "\",\"far\":\"unknown\",\"shake\":\"adjust\"},\"observed\":" +
            (restore ? "false,\"sample\":null,\"restore\":2" : "true,\"sample\":\"" + Sample + "\",\"restore\":0") +
            "}}\n";
    }

    static string Alter(string wire, string from, string to)
    {
        string changed = wire.Replace(from, to);
        if (changed == wire) throw new Exception("fixture " + from);
        return changed;
    }

    static QualityWrite Reopen(string wire)
    {
        return QualityWrite.Recover(Encoding.UTF8.GetBytes(wire), Archive, 3);
    }

    static void InvalidWrites()
    {
        foreach (string id in new[] { null, "", Id + "\n", Id.ToUpperInvariant(), Id.Substring(1) })
        {
            Reject(() => new QualityWrite(id, Status(), Fp, Clip, 5, Choices, Sample, 0));
            var status = Status();
            status.ArchiveId = id;
            Reject(() => new QualityWrite(Id, status, Fp, Clip, 5, Choices, Sample, 0));
            Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, Choices, id, 0));
        }
        foreach (string fp in new[] { null, Fp + "\n", Fp.ToUpperInvariant(), Fp.Substring(1) })
            Reject(() => new QualityWrite(Id, Status(), fp, Clip, 5, Choices, Sample, 0));
        foreach (var status in new[] { null, new StatusReply(), Status(8, 3, true), Status(0), Status(-1),
            Status(Max), Status(Int64.MaxValue), Status(8, 0), Status(8, -1), Status(8, 9) })
            Reject(() => new QualityWrite(Id, status, Fp, Clip, 0, Choices, Sample, 0));
        Reject(() => new QualityWrite(Id, Status(), Fp, null, 5, Choices, Sample, 0));
        Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, Choices, Id, 0));
        foreach (long version in new long[] { -1, 1, 9, Max, Int64.MinValue, Int64.MaxValue })
            Reject(() => new QualityWrite(Id, Status(), Fp, Clip, version, Choices, Sample, 0));
        foreach (long restore in new long[] { -1, 0, 1, 5, 6, Max, Int64.MaxValue })
            Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, Older, null, restore));
        Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, Choices, null, 2));
        Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, Older, Sample, 2));
        var single = new HistoryClip(1, 0, 1, 0, 1);
        Reject(() => new QualityWrite(Id, Status(), Fp, single, 5, Choices, Sample, 0));
        Reject(() => new QualityWrite(Id, Status(), Fp, single, 5, Older, null, 2));
        Reject(() => new QualityWrite(Id, Status(5, 5), Fp, Clip, 5, Choices, Sample, 0));
        Reject(() => new QualityWrite(Id, Status(5, 4), Fp, Clip, 5, Older, null, 2));
        foreach (var answers in new[] { null, new string[3], new string[5], new[] { "keep", "keep", "keep", "keep" } })
            Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, answers, Sample, 0));
        foreach (string value in new[] { null, "", "Good", "good\n", "unknown\"", "other" })
        {
            for (int i = 0; i < Choices.Length; ++i)
            {
                var answers = (string[])Choices.Clone();
                answers[i] = value;
                Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, answers, Sample, 0));
            }
        }
        var empty = new[] { "unknown", "unknown", "unknown", "unknown" };
        Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 0, empty, Sample, 0));
        Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 5, empty, null, 2));
        empty[0] = "keep";
        Reject(() => new QualityWrite(Id, Status(), Fp, Clip, 0, empty, Sample, 0));
    }

    static void Requests()
    {
        var choices = (string[])Choices.Clone();
        var status = Status();
        var manual = new QualityWrite(Id, status, Fp, Clip, 5, choices, Sample, 0);
        choices[0] = "keep";
        manual.Answers[1] = "good";
        manual.Request(false)[0] = 0;
        status.ArchiveId = Id;
        status.Revision++;
        status.RecordingCount++;
        var restore = new QualityWrite(Id, Status(), Fp, Clip, 5, Older, null, 2);
        foreach (var write in new[] { manual, restore })
        {
            bool restoring = write == restore;
            string request = Expected(restoring), lookup = request.Replace("quality.save", "quality.lookup");
            Check(Encoding.ASCII.GetString(write.Request(false)) == request);
            Check(Encoding.ASCII.GetString(write.Request(true)) == lookup);
            var payload = write.Request(false);
            var copy = QualityWrite.Recover(payload, Archive, 3);
            Array.Clear(payload, 0, payload.Length);
            Check(write.Recordings == 3 && copy.Recordings == 3 && copy.Recovered && !write.Recovered);
            Check(Encoding.ASCII.GetString(copy.Request(false)) == request);
            foreach (var item in new[] { write, copy })
            {
                Check(item.Id == Id && item.ArchiveId == Archive && item.Revision == 8 &&
                      item.Fingerprint == Fp && item.Clip.Same(Clip) && item.Version == 5);
                Check(item.Sample == (restoring ? null : Sample) && item.Restore == (restoring ? 2 : 0) &&
                      item.Observed == !restoring);
                Check(String.Join("/", item.Answers) == String.Join("/", restoring ? Older : Choices));
                Check(Encoding.ASCII.GetString(item.Request(true)) == lookup);
            }
        }
        foreach (string shake in new[] { "keep", "unknown", "good", "adjust" })
        {
            var answers = new[] { "good", "keep", "unknown", shake };
            var first = new QualityWrite(Id, Status(1, 1), Fp, Clip, 0, answers, Sample, 0);
            Check(first.Observed == (shake == "good" || shake == "adjust"));
            Check(QualityWrite.Recover(first.Request(false), Archive, 1).Observed == first.Observed);
        }
        var withdrawn = new[] { "unknown", "unknown", "unknown", "unknown" };
        Check(!new QualityWrite(Id, Status(), Fp, Clip, 5, withdrawn, Sample, 0).Observed);
        Check(!new QualityWrite(Id, Status(), Fp, Clip, 5, withdrawn, null, 3).Observed);
        foreach (var clip in new[] { new HistoryClip(31, 0, 600000, -Int64.MaxValue, 1024),
            new HistoryClip(0, Int64.MaxValue - 1, Int64.MaxValue, Int64.MaxValue - 1, 1),
            new HistoryClip(1, 9007199254740993L, 9007199254740995L, -9007199254740993L, 2) })
        {
            var write = new QualityWrite(Id, Status(Max - 1, Int32.MaxValue), Fp, clip, Max - 1,
                                         withdrawn, Sample, 0);
            var copy = QualityWrite.Recover(write.Request(false), Archive, Int32.MaxValue);
            Check(copy.Clip.Same(clip) && copy.Version == Max - 1 && copy.Revision == Max - 1);
        }
    }

    static void Recovery()
    {
        string wire = Expected();
        Reject(() => QualityWrite.Recover(null, Archive, 3));
        Reject(() => QualityWrite.Recover(Encoding.ASCII.GetBytes(wire), Id, 3));
        Reject(() => QualityWrite.Recover(Encoding.ASCII.GetBytes(wire), null, 3));
        foreach (int count in new[] { -1, 0, 8, 9 })
            Reject(() => QualityWrite.Recover(Encoding.ASCII.GetBytes(wire), Archive, count));
        foreach (string bad in new[] { "", "\ufeff" + wire, wire + "\n", wire + wire, wire.TrimEnd(),
            wire.TrimEnd() + "\r\n", wire + "x", " " + wire, wire.Replace(",", ",\t"),
            wire.Replace("save", "lookup"), wire.Replace("save", "history"), wire.Replace("v\":1", "v\":2"),
            wire.Replace("\"v\":1,\"op\":\"quality.save\"", "\"op\":\"quality.save\",\"v\":1"),
            wire.Replace("stream\":1", "stream\":32"), wire.Replace("\"0\"", "\"-0\""),
            wire.Replace("\"9000\"", "\"09000\""), wire.Replace("\"600000\"", "\"600001\""),
            wire.Replace("\"9000\"", "9000"), wire.Replace("frames\":3", "frames\":1"),
            wire.Replace("observed\":true", "observed\":false"), wire.Replace("true", "1"),
            wire.Replace("version\":5", "version\":9"), wire.Replace("version\":5", "version\":05"),
            wire.Replace("rev\":8", "rev\":1000000000000"), wire.Replace("court", "co\\u0075rt"),
            wire.Replace("good", "private"), wire.Replace(Sample, Id), wire.Replace("adjust", "keep"),
            Expected(true).Replace("false", "true"), Expected(true).Replace("unknown", "keep"),
            Expected(true).Replace("restore\":2", "restore\":5"), Expected(true).Replace("null", "\"\""),
            new string(' ', 65536) + wire })
            Reject(() => Reopen(bad));
        foreach (string field in new[] { "\"v\":1", "\"rev\":8", "\"fingerprint\":\"" + Fp + "\"",
            "\"stream\":1", "\"version\":5", "\"feet\":\"keep\"", "\"observed\":true",
            "\"sample\":\"" + Sample + "\"" })
        {
            Reject(() => Reopen(Alter(wire, field + ",", "")));
            Reject(() => Reopen(Alter(wire, field, field + "," + field)));
            Reject(() => Reopen(Alter(wire, field, "\"extra\":null," + field)));
        }
        // Another valid clip must remain distinguishable all the way to lookup.
        string other = Alter(wire, "\"600000\"", "\"599999\"");
        var next = Reopen(other);
        Check(!next.Clip.Same(Clip) && Encoding.ASCII.GetString(next.Request(true)) ==
              other.Replace("quality.save", "quality.lookup"));
    }

    static string Saved(long rev = 9, int recordings = 3)
    {
        return "{\"id\":\"" + Id + "\",\"ok\":true,\"rev\":" + rev +
            ",\"result\":{\"state\":\"saved\",\"fingerprint\":\"" + Fp + "\",\"version\":" + rev +
            ",\"recordings\":" + recordings + "}}\n";
    }

    static QualityReceipt Read(QualityWrite write, string wire, bool lookup, StatusReply current)
    {
        using (var stream = new MemoryStream(Encoding.UTF8.GetBytes(wire)))
            return write.Read(stream, lookup, current);
    }

    static void Receipts()
    {
        var write = Write();
        var pending = Reopen(Expected());
        var later = Status(12, 5, true);
        string wire = Saved();
        var saved = Read(write, wire, false, Status());
        Check(saved.State == "saved" && saved.Revision == 9 && saved.Recordings == 3 && saved.Hint == null);
        foreach (var item in new[] { write, pending })
        {
            foreach (var current in new[] { Status(), Status(9), later })
            {
                var found = Read(item, wire, true, current);
                Check(found.State == "saved" && found.Revision == 9 && found.Recordings == 3 && found.Hint == null);
            }
            Check(later.Revision == 12 && later.RecordingCount == 5);
            foreach (var current in new[] { null, new StatusReply(), Status(7), Status(11, 0),
                Status(9, 4), Status(10, 5), Status(12, 2), Status(Max + 1) })
                Reject(() => Read(item, wire, true, current));
            foreach (string bad in new[] { Saved(8), Saved(10), Saved(9, 0), Saved(9, 6),
                wire.Replace(Id, Sample), wire.Replace(Fp, new string('e', 64)), wire.Replace("saved", "absent"),
                wire.Replace("version\":9", "version\":8"), wire.Replace("rev\":9", "rev\":10") })
                Reject(() => Read(item, bad, true, later));
        }
        var wrong = Status();
        wrong.ArchiveId = Id;
        Reject(() => Read(write, wire, false, wrong));
        Reject(() => Read(pending, wire, true, wrong));
        using (var stream = new MemoryStream(Encoding.ASCII.GetBytes(wire)))
        {
            Reject(() => pending.Read(stream, true, wrong));
            Check(stream.Position == stream.Length);
        }
        Reject(() => Read(pending, wire, false, Status()));
        Reject(() => Read(write, wire, false, Status(8, 3, true)));
        Reject(() => Read(write, wire, false, Status(9)));
        Reject(() => Read(write, wire, false, Status(8, 4)));
        Reject(() => Read(write, Saved(9, 2), true, later));
        Reject(() => Read(pending, Saved(9, 2), true, later));
        Reject(() => Read(pending, Saved(9, 4), true, later));
        Reject(() => Read(pending, Saved(9, 8), true, Status(12, 8)));
        Reject(() => Read(Reopen(Expected(true)), Saved(9, 7), true, Status(12, 7)));
        var max = new QualityWrite(Id, Status(Max - 1, Int32.MaxValue), Fp, Clip, Max - 1, Choices, Sample, 0);
        Check(Read(max, Saved(Max, Int32.MaxValue), false, Status(Max - 1, Int32.MaxValue)).Revision == Max);
        string absent = "{\"id\":\"" + Id + "\",\"ok\":true,\"rev\":12,\"result\":{\"state\":\"absent\"," +
            "\"fingerprint\":\"" + Fp + "\"}}\n";
        var missing = Read(pending, absent, true, later);
        Check(missing.State == "absent" && missing.Revision == 12 && missing.Recordings == 0 && missing.Hint == null);
        Check(Read(write, absent.Replace("12", "8"), true, Status()).State == "absent");
        Reject(() => Read(write, absent.Replace("12", "8"), false, Status()));
        Reject(() => Read(write, absent, true, Status(8, 4)));
        Reject(() => Read(write, absent, true, Status(11, 5)));
        Check(Read(write, absent, true, Status(11, 5, true)).State == "absent");
        foreach (string bad in new[] { absent.Replace("12", "11"), absent.Replace("12", "7"),
            absent.Replace(Id, Archive), absent.Replace(Fp, new string('a', 64)), absent.Replace("absent", "saved"),
            absent.Replace("\"state\"", "\"version\":9,\"state\""),
            absent.Replace("\"state\"", "\"recordings\":3,\"state\"") })
            Reject(() => Read(pending, bad, true, later));
    }

    static void Framing()
    {
        var write = Write();
        string wire = Saved();
        Check(Read(write, wire.Replace("\n", "\r\n"), false, Status()).State == "saved");
        foreach (string bad in new[] { "", "\ufeff" + wire, wire + wire, wire + "x", wire.TrimEnd(),
            wire.Replace("saved", "save\\u0064"), wire.Replace("saved", "保存"), wire.Replace("true", "1"),
            wire.Replace("true", "false"), wire.Replace("saved", "failed"), wire.Replace(Fp, Id),
            wire.Replace(Id, Archive), Saved(8), Saved(10), Saved(9, 2), Saved(9, 4),
            wire.Replace("version\":9", "version\":8"), wire.Replace("rev\":9", "rev\":10"),
            new string(' ', 1048576) + wire })
            Reject(() => Read(write, bad, false, Status()));
        foreach (string field in new[] { "\"rev\":9", "\"version\":9", "\"recordings\":3" })
        {
            foreach (string number in new[] { "-1", "0", "09", "9.0", "9e0", "\"9\"", "true",
                "2147483648", "1000000000000", "9223372036854775808" })
                Reject(() => Read(write, Alter(wire, field, field.Substring(0, field.Length - 1) + number),
                                  false, Status()));
        }
        foreach (string field in new[] { "\"id\":\"" + Id + "\"", "\"rev\":9", "\"ok\":true",
            "\"state\":\"saved\"", "\"fingerprint\":\"" + Fp + "\"", "\"version\":9" })
        {
            Reject(() => Read(write, Alter(wire, field + ",", ""), false, Status()));
            Reject(() => Read(write, Alter(wire, field, field + "," + field), false, Status()));
            Reject(() => Read(write, Alter(wire, field, "\"extra\":null," + field), false, Status()));
        }
    }

    static void Errors()
    {
        var write = Write();
        foreach (string tokens in new[] { "INVALID:invalid:false", "DENIED:denied:false", "DENIED:expired:false",
            "CONFLICT:conflict:false", "BUSY:busy:true", "NO_SPACE:space:true", "MISSING:missing:true",
            "STALE:stale:true", "UNAVAILABLE:archive:false", "UNAVAILABLE:archive:true" })
        {
            string[] parts = tokens.Split(':');
            string wire = "{\"id\":\"" + Id + "\",\"ok\":false,\"error\":\"" + parts[0] +
                "\",\"retry\":" + parts[2] + ",\"hint\":\"" + parts[1] + "\"}\n";
            var failed = Read(write, wire, false, Status());
            Check(failed.State == "failed" && failed.Hint == parts[1] && failed.Revision == 0 && failed.Recordings == 0);
            if (parts[1] == "expired" || parts[1] == "stale")
                Reject(() => Read(write, wire, true, Status()));
            else Check(Read(write, wire, true, Status()).Hint == parts[1]);
            if (parts[1] == "expired")
            {
                var restore = new QualityWrite(Id, Status(), Fp, Clip, 5, Older, null, 2);
                Reject(() => Read(restore, wire, false, Status()));
            }
            foreach (string bad in new[] { wire.Replace(Id, Sample), wire.Replace(parts[0], "OTHER"),
                wire.Replace(parts[1], "changed"), wire.Replace("\"ok\":false", "\"ok\":true"),
                wire.Replace("\"ok\":false", "\"ok\":false,\"rev\":9"),
                wire.Replace("\"retry\"", "\"retry\":true,\"retry\"") })
                Reject(() => Read(write, bad, false, Status()));
            if (parts[0] != "UNAVAILABLE")
                Reject(() => Read(write, Alter(wire, "\"retry\":" + parts[2],
                    "\"retry\":" + (parts[2] == "true" ? "false" : "true")), false, Status()));
        }
    }

    static void Main()
    {
        System.Threading.Thread.CurrentThread.CurrentCulture = CultureInfo.InvariantCulture;
        InvalidWrites();
        Requests();
        Recovery();
        Receipts();
        Framing();
        Errors();
        Console.WriteLine("checks=" + checks);
    }
}
