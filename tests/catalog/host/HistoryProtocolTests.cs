using System;
using System.Globalization;
using System.IO;
using System.Text;

// Exercise the production reader and request encoder independently of the UI.
internal static class HistoryProtocolTests
{
    static readonly string Archive = new string('a', 32), Id = new string('b', 32), Fp = new string('c', 64);
    const string A = "{\"stream\":0,\"startTicks\":\"100\",\"stopTicks\":\"200\",\"firstPts\":\"-50\",\"frames\":2}";
    const string B = "{\"stream\":0,\"startTicks\":\"101\",\"stopTicks\":\"200\",\"firstPts\":\"-49\",\"frames\":2}";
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

    static StatusReply Status(long revision = 100)
    {
        return new StatusReply { Ok = true, ArchiveId = Archive, Revision = revision, RecordingCount = 1, ReadOnly = true };
    }

    static string Row(long version, long previous = 0, string clip = A, string court = "good",
                      long origin = -1, long shake = 0, long restore = 0)
    {
        return "{\"clip\":" + clip + ",\"version\":" + version + ",\"previous\":" + previous +
            ",\"restore\":" + restore + ",\"answers\":{\"court\":\"" + court +
            "\",\"feet\":\"unknown\",\"far\":\"unknown\",\"shake\":\"" + (shake == 0 ? "unknown" : "adjust") +
            "\"},\"origins\":{\"court\":" + (origin < 0 ? version : origin) +
            ",\"feet\":0,\"far\":0,\"shake\":" + shake + "},\"observed\":" + (shake == version ? "true" : "false") +
            ",\"cameraVersion\":null,\"courtVersion\":null}";
    }

    static string Page(string rows, long total = 1, int offset = 0, long revision = 100)
    {
        return "{\"id\":\"" + Id + "\",\"ok\":true,\"rev\":" + revision +
            ",\"result\":{\"fingerprint\":\"" + Fp + "\",\"supported\":true,\"offset\":" + offset +
            ",\"total\":" + total + ",\"rows\":[" + rows + "]}}\n";
    }

    static HistoryPage Read(string wire, HistoryClip clip = null, int offset = 0, long revision = 100)
    {
        using (var input = new MemoryStream(Encoding.UTF8.GetBytes(wire)))
            return DesktopProtocol.ReadHistory(input, Id, Status(revision), Fp, clip, offset);
    }

    static void Bad(string wire, string from, string to)
    {
        string altered = wire.Replace(from, to);
        if (wire == altered) throw new Exception("missing fixture field");
        Reject(() => Read(altered));
    }

    static void Requests()
    {
        var status = Status();
        string request = "{\"v\":1,\"op\":\"quality.history\",\"id\":\"" + Id +
            "\",\"archive\":\"" + Archive + "\",\"rev\":100,\"body\":{\"fingerprint\":\"" + Fp +
            "\",\"clip\":null,\"offset\":0}}\n";
        Check(Encoding.ASCII.GetString(DesktopProtocol.HistoryRequest(Id, status, Fp, null, 0)) == request);
        var exact = new HistoryClip(0, 100, 200, -50, 2);
        Check(Encoding.ASCII.GetString(DesktopProtocol.HistoryRequest(Id, status, Fp, exact, 20)) ==
              request.Replace("null", A).Replace("offset\":0", "offset\":20"));
        foreach (string id in new[] { null, "", Id + "\n", Id.ToUpperInvariant(), Id.Substring(1) })
        {
            Reject(() => DesktopProtocol.HistoryRequest(id, status, Fp, null, 0));
            var bad = Status();
            bad.ArchiveId = id;
            Reject(() => DesktopProtocol.HistoryRequest(Id, bad, Fp, null, 0));
        }
        foreach (string fp in new[] { null, "", Fp + "\n", Fp.ToUpperInvariant(), Fp.Substring(1) })
            Reject(() => DesktopProtocol.HistoryRequest(Id, status, fp, null, 0));
        foreach (int offset in new[] { -20, -1, 1, 19, 21, Int32.MaxValue })
            Reject(() => DesktopProtocol.HistoryRequest(Id, status, Fp, exact, offset));
        foreach (var bad in new[] { null, new StatusReply(), Status(-1), Status(1000000000000) })
            Reject(() => DesktopProtocol.HistoryRequest(Id, bad, Fp, null, 0));
    }

    static void Ranges()
    {
        var exact = new HistoryClip(0, 100, 200, -50, 2);
        foreach (string other in new[] { B, A.Replace("100", "101"), A.Replace("200", "199"),
            A.Replace("stream\":0", "stream\":1"), A.Replace("-50", "-49"), A.Replace("frames\":2", "frames\":1") })
        {
            string wire = Page(Row(2, clip: other));
            Check(Read(wire).Rows[0].Clip.Json() == other);
            Reject(() => Read(wire, exact));
        }
        foreach (var clip in new[] {
            new HistoryClip(31, 0, 600000, -Int64.MaxValue, 1024),
            new HistoryClip(3, 9007199254740993L, 9007199254740994L, -9007199254740993L, 1),
            new HistoryClip(0, Int64.MaxValue - 1, Int64.MaxValue, Int64.MaxValue - 1, 1) })
        {
            string row = Row(2, clip: clip.Json());
            Check(Read(Page(row), clip).RowsJson() == "[" + row + "]");
        }
        string one = Page(Row(2));
        foreach (string ticks in new[] { "00", "+1", "-0", " 1", "1 ", "1e2", "100.0", "-1",
            "199", "200", "201", "9223372036854775808", "-9223372036854775809" })
            Bad(one, "\"100\"", "\"" + ticks + "\"");
        foreach (string pts in new[] { "-0", "01", "-01", "+1", "-9223372036854775808",
            "-9223372036854775708", "9223372036854775708", "9223372036854775808" })
            Bad(one, "\"-50\"", "\"" + pts + "\"");
        Bad(one, "\"-50\"", "-50");
        Bad(one, "\"200\"", "\"600101\"");
        Bad(one, "\"100\"", "100");
        foreach (string stream in new[] { "-1", "32", "01", "\"0\"", "null", "false" })
            Bad(one, "\"stream\":0", "\"stream\":" + stream);
        foreach (string frames in new[] { "0", "-1", "101", "1025", "2.0", "1e0", "true" })
            Bad(one, "\"frames\":2", "\"frames\":" + frames);
        Reject(() => Read(Page(Row(2, clip: A.Replace("frames\":2", "frames\":1"), shake: 2))));
        Reject(() => new HistoryClip(0, -1, Int64.MaxValue, 0, 1));
        Reject(() => new HistoryClip(32, 0, 2, 0, 1));
    }

    static void Pages()
    {
        string empty = Page("", 0);
        Check(Read(empty).Supported && Read(empty).Rows.Count == 0 && Read(empty).Hint == null);
        Check(!Read(empty.Replace("supported\":true", "supported\":false")).Supported);
        Check(Read(Page("", 1, 20), offset: 20).Rows.Count == 0);
        var tail = new string[8];
        for (int i = 0; i < 8; i++)
            tail[i] = Row(9 - i, i == 7 ? 0 : 8 - i, court: i % 2 == 0 ? "adjust" : "good");
        var large = Read(Page(String.Join(",", tail), 2147483648L, 2147483640, 999999999999L),
                         offset: 2147483640, revision: 999999999999L);
        Check(large.Total == 2147483648L && large.Rows.Count == 8);
        Check(Read(Page(Row(999999999999L), revision: 999999999999L), revision: 999999999999L)
              .Rows[0].Version == 999999999999L);

        var exact = new HistoryClip(0, 100, 200, -50, 2);
        var rows = new string[20];
        for (int i = 0; i < 20; i++) rows[i] = Row(22 - i, 21 - i, court: i % 2 == 0 ? "good" : "adjust");
        string head = String.Join(",", rows);
        string wire = Page(head, 21);
        var first = Read(wire, exact);
        var last = Read(Page(Row(2), 21, 20), exact, 20);
        Check(first.Rows.Count == 20 && first.RowsJson() == "[" + head + "]" && first.Rows[19].Previous == 2);
        Check(last.Rows.Count == 1 && last.Rows[0].Previous == 0 && last.Rows[0].Version == 2);
        first.Rows[19].CheckPrevious(last.Rows[0]);
        HistoryPage.CheckAdjacent(first, last, 100, exact, 0);
        Check(first.Rows.Count == 20 && last.Rows.Count == 1);
        Reject(() => HistoryPage.CheckAdjacent(last, first, 100, exact, 0));
        Reject(() => HistoryPage.CheckAdjacent(first, last, 100, exact, 1));
        Reject(() => HistoryPage.CheckAdjacent(first, last, 100, exact, 20));
        Reject(() => HistoryPage.CheckAdjacent(first, last, 100, exact, 2147483640));
        Reject(() => HistoryPage.CheckAdjacent(first, Read(Page(Row(2))), 100, exact, 0));
        Reject(() => first.Rows[19].CheckPrevious(null));
        Reject(() => first.Rows[19].CheckPrevious(Read(Page(Row(2, clip: B))).Rows[0]));
        Reject(() => first.Rows[19].CheckPrevious(Read(Page(Row(2, court: "adjust"))).Rows[0]));
        Reject(() => first.Rows[19].CheckPrevious(Read(Page(Row(3))).Rows[0]));
        Reject(() => Read(Page(head + "," + Row(2), 21)));
        Reject(() => Read(Page(head, 20)));
        Reject(() => Read(Page(head, 22)));
        Reject(() => Read(Page(head, 21, 20), exact, 20));
        Reject(() => Read(Page(Row(2), 21, 20), exact));
        Reject(() => Read(Page(Row(99), 21, 20), exact, 20));
        Reject(() => Read(Page(Row(3, 2), 21, 20), exact, 20));
        string separate = wire.Replace("\"previous\":2,", "\"previous\":0,");
        Check(Read(separate).Rows.Count == 20);
        Reject(() => Read(separate, exact));
        Reject(() => Read(Page(Row(2), 0)));
        Reject(() => Read(Page(Row(2), 2)));
        Reject(() => Read(Page(Row(2), 1).Replace("supported\":true", "supported\":false")));
        Reject(() => Read(Page(Row(2), 2, 0, 2), revision: 2));
        Reject(() => Read(Page("", 0, 20)));
    }

    static void Boundaries()
    {
        var rows = new string[20];
        for (int i = 0; i < 20; i++) rows[i] = Row(23 - i, 22 - i, court: i % 2 == 0 ? "adjust" : "good");
        // Even an unseen previous row cannot be unchanged. If every answer
        // was inherited, no new observation or withdrawal could have occurred.
        string old = rows[19];
        rows[19] = Row(4, 3, origin: 3, shake: 3).Replace("\"unknown\"", "\"good\"")
            .Replace("\"feet\":0", "\"feet\":3").Replace("\"far\":0", "\"far\":3");
        Reject(() => Read(Page(String.Join(",", rows), 22)));
        // Revision 2 can only be the first check, never a withdrawal of all answers.
        rows[19] = Row(4, 3, court: "unknown", origin: 0, restore: 2);
        Reject(() => Read(Page(String.Join(",", rows), 22)));
        rows[19] = old;
        rows[0] = Row(23, 22, court: "adjust", origin: 3, restore: 3);
        var first = Read(Page(String.Join(",", rows), 22));
        var last = Read(Page(Row(3, 2, court: "adjust") + "," + Row(2), 22, 20), offset: 20);
        HistoryPage.CheckAdjacent(first, last, 100, null, 0);
        Check(first.Rows.Count == 20 && last.Rows.Count == 2);
        var restoredAgain = Row(5, 4, court: "adjust", origin: 3, restore: 3);
        rows[18] = restoredAgain;
        rows[19] = Row(4, 3, origin: 2, restore: 2);
        var alternating = Read(Page(String.Join(",", rows), 22));
        HistoryPage.CheckAdjacent(alternating, last, 100, null, 0);
        Check(alternating.Rows[19].Restore == 2 && alternating.Rows[18].Restore == 3);
        rows[18] = restoredAgain.Replace("\"court\":\"adjust\"", "\"court\":\"good\"")
            .Replace("\"far\":\"unknown\"", "\"far\":\"adjust\"").Replace("\"far\":0", "\"far\":3");
        Reject(() => Read(Page(String.Join(",", rows), 22)));
        foreach (var wrong in new[] { Row(3, 2, court: "adjust", shake: 3), Row(3, clip: B, court: "adjust") })
        {
            var mismatch = Read(Page(wrong + "," + Row(2), 22, 20), offset: 20);
            Reject(() => HistoryPage.CheckAdjacent(first, mismatch, 100, null, 0));
        }
    }

    static void HiddenReferences()
    {
        // The referenced version is older than the visible page. The oldest
        // visible row for this clip cannot disown it or skip over it.
        var rows = new string[20];
        for (int i = 0; i < 18; ++i)
            rows[i] = Row(45 - i, clip: B.Replace("\"101\"", "\"" + (101 + i) + "\""));
        rows[18] = Row(23, 22, court: "adjust", origin: 3, restore: 3);
        rows[19] = Row(22, 3);
        Check(Read(Page(String.Join(",", rows), 22)).Total == 22);
        rows[19] = Row(22, 0);
        Reject(() => Read(Page(String.Join(",", rows), 22)));
        rows[19] = Row(22, 2);
        Reject(() => Read(Page(String.Join(",", rows), 22)));
        // A restoration proves that its hidden target had only unknown
        // answers. That target itself needed a predecessor for this clip.
        for (int i = 0; i < 19; ++i)
            rows[i] = Row(24 - i, clip: B.Replace("\"101\"", "\"" + (101 + i) + "\""));
        rows[19] = Row(5, 4, court: "unknown", origin: 0, restore: 3);
        Check(Read(Page(String.Join(",", rows), 23)).Total == 23);
        Reject(() => Read(Page(String.Join(",", rows), 22)));
    }

    static void SelectionReferences()
    {
        var rows = new string[20];
        for (int i = 0; i < 18; ++i)
            rows[i] = Row(80 - i, clip: B.Replace("\"101\"", "\"" + (102 + i) + "\""));
        rows[18] = Row(15, 10);
        rows[19] = Row(14, 8, clip: B);
        var all = Read(Page(String.Join(",", rows), 22));
        var clip = all.Rows[18].Clip;
        string filtered = rows[18] + "," + Row(10, court: "adjust");
        var valid = Read(Page(filtered, 2), clip);
        HistoryPage.CheckSelection(all, 0, valid, 0, clip);
        foreach (long prior in new long[] { 8, 7 })
        {
            // Revision 8 belongs to B. A third version of A would leave
            // insufficient space for B's known earlier revision even at 7.
            var bad = Read(Page(rows[18] + "," + Row(10, prior, court: "adjust") + "," + Row(prior), 3), clip);
            Reject(() => HistoryPage.CheckSelection(all, 0, bad, 0, clip));
        }
        // Adjacent ranges from two queries share no visible entries, but
        // still have to agree about the last row's immediate predecessor.
        var newer = new string[20];
        for (int i = 0; i < 20; ++i)
            newer[i] = Row(86 - i*2, 84 - i*2, court: i%2 == 0 ? "good" : "adjust");
        var last = Read(Page(Row(46), 21, 20), offset: 20);
        HistoryPage.CheckSelection(last, 20, Read(Page(String.Join(",", newer), 21), clip), 0, clip);
        newer[19] = Row(48, 45, court: "adjust");
        var wrong = Read(Page(String.Join(",", newer), 21), clip);
        Reject(() => HistoryPage.CheckSelection(last, 20, wrong, 0, clip));
        // The last filtered row identifies the next row, which is the
        // first matching revision on the recording page and has no prior.
        rows[0] = Row(46);
        for (int i = 1; i < 20; ++i)
            rows[i] = Row(46-i, clip: B.Replace("\"101\"", "\"" + (102 + i) + "\""));
        var tail = Read(Page(String.Join(",", rows), 60, 40), offset: 40);
        newer[19] = Row(48, 46, court: "adjust");
        var head = Read(Page(String.Join(",", newer), 21), clip);
        HistoryPage.CheckSelection(tail, 40, head, 0, clip);
        var extra = Read(Page(String.Join(",", newer), 22), clip);
        Reject(() => HistoryPage.CheckSelection(tail, 40, extra, 0, clip));
    }

    static void Relations()
    {
        string one = Row(2, shake: 2), two = Row(4, 2, court: "adjust", shake: 2);
        string other = Row(3, clip: B);
        string withdraw = Row(5, 4, court: "unknown", origin: 0);
        string restore = Row(7, 5, origin: 2, shake: 2, restore: 2);
        string repeat = Row(8, 7, origin: 2, court: "good");
        string again = Row(9, 8, origin: 2, shake: 2, restore: 7);
        string rows = String.Join(",", again, repeat, restore, withdraw, two, other, one);
        Check(Read(Page(rows, 7)).RowsJson() == "[" + rows + "]");
        Check(Read(Page(Row(3, 2) + "," + one, 2)).Rows.Count == 2);
        Check(Read(Page(Row(3, 2, court: "adjust", shake: 3) + "," + one, 2)).Rows[0].Observed);
        Check(Read(Page(Row(3, 2, court: "adjust", shake: 2) + "," + one, 2)).Rows[0].Observed == false);
        foreach (string invalid in new[] {
            Row(0), Row(1), Row(101), Row(3, 3), Row(3, 4), Row(3, 2), Row(3, 1),
            Row(2, origin: 0), Row(2, origin: 1), Row(2, origin: 3), Row(3, origin: 2),
            Row(2, court: "unknown"), Row(2, court: "unknown", origin: 0),
            Row(2, court: "keep"), Row(2, court: "Good"), Row(2, court: "private"),
            Row(2, restore: 2), one.Replace("true", "false"), Row(2).Replace("false", "true") })
            Reject(() => Read(Page(invalid)));
        foreach (string invalid in new[] {
            Row(2), Row(3), Row(3, 2, clip: B), Row(3, 2, shake: 2),
            Row(3, 2, court: "adjust", origin: 2), Row(3, 2, restore: 2),
            Row(3, 2, restore: 1, origin: 1), Row(4, 3), Row(4, 2, origin: 3) })
            Reject(() => Read(Page(invalid + "," + one, 2)));
        foreach (string invalid in new[] {
            Row(5, 2), Row(5, 3), Row(5, 4, restore: 2), Row(5, 4, restore: 2, origin: 2),
            Row(5, 4, restore: 3, origin: 2, shake: 2), Row(5, 4, restore: 2, origin: 2, shake: 3),
            Row(5, 4, origin: 2), Row(5, 4, origin: 3), Row(5, 4, origin: 4) })
            Reject(() => Read(Page(invalid + "," + two + "," + other + "," + one, 4)));
        Reject(() => Read(Page(one + "," + two, 2)));
        Reject(() => Read(Page(other + "," + other, 2)));
        Reject(() => Read(Page(two.Replace("\"shake\":2", "\"shake\":0") + "," + one, 2)));
        Reject(() => Read(Page(restore + "," + withdraw + "," + two + "," + one, 4)
            .Replace("\"restore\":2", "\"restore\":3")));
    }

    static void Framing()
    {
        string wire = Page(Row(2));
        Check(Read(wire.Replace("\n", "\r\n")).Rows.Count == 1);
        foreach (string bad in new[] { "\ufeff" + wire, wire + wire, wire + "x", wire.TrimEnd(),
            wire.Replace("\"clip\"", "\"cli\\u0070\""), wire.Replace("court", "co\turt"),
            wire.Replace("\"clip\"", "\"片\""), new string(' ', 1048576) + wire })
            Reject(() => Read(bad));
        Bad(wire, Id, Archive);
        Bad(wire, Fp, new string('d', 64));
        Bad(wire, "\"rev\":100", "\"rev\":101");
        Bad(wire, "\"version\":2", "\"version\":02");
        Bad(wire, "\"ok\":true", "\"ok\":1");
        Bad(wire, "\"offset\":0", "\"offset\":20");
        Bad(wire, "\"total\":1", "\"total\":1000000000000");
        Bad(wire, "\"observed\":false", "\"observed\":0");
        Bad(wire, "\"supported\":true", "\"supported\":\"true\"");
        Bad(wire, "\"cameraVersion\":null", "\"cameraVersion\":0");
        Bad(wire, "\"courtVersion\":null", "\"courtVersion\":\"null\"");
        foreach (string field in new[] { "\"ok\":true", "\"supported\":true", "\"version\":2",
            "\"stream\":0", "\"court\":\"good\"", "\"court\":2", "\"cameraVersion\":null" })
        {
            Bad(wire, field, field + "," + field);
            Bad(wire, field + ",", "");
            Bad(wire, field, "\"extra\":null," + field);
        }
    }

    static void Failures()
    {
        foreach (string tokens in new[] { "INVALID:invalid:false", "DENIED:denied:false",
            "CONFLICT:conflict:false", "BUSY:busy:true", "NO_SPACE:space:true", "MISSING:missing:true",
            "STALE:stale:true", "UNAVAILABLE:archive:false", "UNAVAILABLE:archive:true" })
        {
            string[] parts = tokens.Split(':');
            string wire = "{\"id\":\"" + Id + "\",\"ok\":false,\"error\":\"" + parts[0] +
                "\",\"retry\":" + parts[2] + ",\"hint\":\"" + parts[1] + "\"}\n";
            var page = Read(wire);
            Check(page.Hint == parts[1] && page.Rows.Count == 0);
            Bad(wire, parts[0], "OTHER");
            Bad(wire, parts[1], "private");
            Bad(wire, "\"ok\":false", "\"ok\":true");
            Bad(wire, "\"ok\":false", "\"rev\":100,\"ok\":false");
            if (parts[0] != "UNAVAILABLE")
                Bad(wire, "\"retry\":" + parts[2], "\"retry\":" + (parts[2] == "true" ? "false" : "true"));
        }
    }

    static void Main()
    {
        System.Threading.Thread.CurrentThread.CurrentCulture = CultureInfo.InvariantCulture;
        Requests();
        Ranges();
        Pages();
        Boundaries();
        HiddenReferences();
        SelectionReferences();
        Relations();
        Framing();
        Failures();
        Console.WriteLine("checks=" + checks);
    }
}
