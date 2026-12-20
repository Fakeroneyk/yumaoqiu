// Exercise the text and gesture rules used by the native window, without
// creating a Form. Focus, layout and real input require a desktop test.
using System;
using System.Globalization;
using System.IO;
using System.Threading;
using System.Windows.Forms;

internal static class QualityDialogTests
{
    static readonly string Fingerprint = new string('b', 56) + "0123abcd";
    static readonly HistoryClip Clip = new HistoryClip(3, 60001, 120001, -227, 60);
    static int checks;

    static void Check(bool ok)
    {
        if (!ok) throw new InvalidOperationException("check " + (checks + 1));
        checks++;
    }

    static void Rejected(Action action)
    {
        try { action(); }
        catch (InvalidDataException) { checks++; return; }
        throw new InvalidOperationException("unexpected approval");
    }

    static HistoryRow Row(long version, long previous, string values, params long[] origins)
    {
        var row = new HistoryRow { Version = version, Previous = previous, Clip = Clip,
                                   Observed = origins[3] == version };
        values.Split(' ').CopyTo(row.Answers, 0);
        origins.CopyTo(row.Origins, 0);
        row.Validate();
        return row;
    }

    static QualityWrite Write(long version, string values, long restore = 0, HistoryClip clip = null)
    {
        var status = new StatusReply { Ok = true, ArchiveId = new string('a', 32),
                                       Revision = 12, RecordingCount = 2 };
        return new QualityWrite(new string('d', 32), status, Fingerprint, clip ?? Clip, version,
            values.Split(' '), restore == 0 ? new string('e', 32) : null, restore);
    }

    static void Contains(QualityDialogText message, params string[] fragments)
    {
        foreach (var fragment in fragments) Check(message.Details.Contains(fragment));
        foreach (char c in "ade") Check(!message.Details.Contains(new string(c, 32)));
    }

    static void Compare()
    {
        var name = new string('球', 249) + "&1.mp4";
        var first = new QualityComparison(Write(0, "good keep keep keep"), null, null);
        var text = new QualityDialogText(first, name);
        Check(text.Confirm == "确认保存新版" && !text.CanDiscard);
        Contains(text, name, "bbbbbbbbbbbb…0123abcd", "主流 3", "00:00:01.000", "00:00:02.000",
            "60001", "120001", "首帧 PTS -227", "60 帧", "尚无前版", "未改", "待核", "看得清");
        Rejected(() => new QualityDialogText(first, ""));
        Rejected(() => new QualityDialogText(first, @"folder\private.mp4"));
        Rejected(() => new QualityDialogText(first, "a\r\n已保存"));
        Contains(new QualityDialogText(first, "a\u2028b"), @"a\u2028b");

        var current = Row(9, 7, "good adjust unknown good", 7, 7, 0, 9);
        var changes = new QualityComparison(Write(9, "unknown keep good adjust"), current, null);
        text = new QualityDialogText(changes, "A&B.mp4");
        Contains(text, "本段现版", "修订 9", "全场", "看得清（来源修订 7）", "主动撤回", "脚底",
            "需要调整（来源修订 7）", "沿用", "远端球员", "抖动", "稳定（来源修订 9）", "有抖动（本次确认）");
        var same = new QualityComparison(Write(9, "good keep keep keep"), current, null);
        text = new QualityDialogText(same, "A&B.mp4");
        Check(text.Confirm == null && !text.CanDiscard);
        Contains(text, "判断无变化", "不追加");
        var target = Row(7, 0, "good adjust unknown adjust", 7, 7, 0, 7);
        current.CheckPrevious(target);
        var restore = Write(9, "good adjust unknown adjust", 7);
        text = new QualityDialogText(new QualityComparison(restore, current, target), "a.mp4");
        Check(text.Confirm == "确认恢复为新版" && !text.CanDiscard);
        Contains(text, "恢复目标", "修订 7", "修订 9", "有抖动（来源修订 7）", "稳定（来源修订 9）");
        Check(!text.Details.Contains("本次确认"));
        var identical = Row(5, 0, "good adjust unknown good", 5, 5, 0, 5);
        text = new QualityDialogText(new QualityComparison(Write(9, "good adjust unknown good", 5),
            current, identical), "a.mp4");
        Check(text.Confirm == null && !text.CanDiscard);
        Contains(text, "判断无变化", "不追加");
        Console.WriteLine("comparison");
    }

    static void Time()
    {
        foreach (long ticks in new[] { 0L, 1L, 59L, 60L, 5400000000L, long.MaxValue - 1 })
        {
            var clip = new HistoryClip(0, ticks, ticks + 1, ticks, 1);
            var write = Write(0, "adjust keep keep keep", 0, clip);
            var text = new QualityDialogText(new QualityComparison(write, null, null), "x");
            Contains(text, ticks.ToString(CultureInfo.InvariantCulture),
                     (ticks + 1).ToString(CultureInfo.InvariantCulture));
            if (ticks == 5400000000L) Check(text.Details.Contains("25:00:00.000"));
            if (ticks == 60L) Check(text.Details.Contains("00:00:00.001"));
        }
        Console.WriteLine("ticks");
    }

    static void Receipt()
    {
        var original = Write(9, "unknown keep good adjust");
        var restore = Write(9, "good adjust unknown adjust", 7);
        var saved = new QualityReceipt { State = "saved", Revision = 13, Recordings = 2 };
        var absent = new QualityReceipt { State = "absent", Revision = 12 };
        foreach (var request in new[] { original, restore })
        {
            var done = new QualityOutcome(request, saved);
            var missing = new QualityOutcome(request, absent);
            foreach (bool reader in new[] { false, true })
            {
                var text = new QualityDialogText(done, 27, reader);
                Check(text.Confirm == (reader ? null : "确认完成") && !text.CanDiscard);
                Contains(text, "已保存", "修订 13", "本段现版", "修订 27");
                text = new QualityDialogText(missing, 9, reader);
                Check(text.CanDiscard == !reader);
                if (reader)
                {
                    Check(text.Confirm == null && !text.Details.Contains("尚未发布"));
                    Contains(text, "只读", "未查到");
                }
                else if (request == restore)
                {
                    Check(text.Confirm == "取回恢复目标");
                    Contains(text, "尚未发布", "恢复目标", "修订 7", "需要调整", "有抖动");
                }
                else
                {
                    Check(text.Confirm == "取回原选择");
                    Contains(text, "尚未发布", "主动撤回", "沿用", "看得清", "有抖动");
                }
                Rejected(() => new QualityDialogText(done, 12, reader));
                Rejected(() => new QualityDialogText(missing, 8, reader));
                Rejected(() => new QualityDialogText(done, 1000000000000L, reader));
            }
        }
        Rejected(() => new QualityDialogText(new QualityOutcome(), 0, false));
        Rejected(() => new QualityDialogText(new QualityOutcome(original,
            new QualityReceipt { State = "failed" }), 9, false));
        var empty = new QualityOutcome(Write(0, "good keep keep keep"), absent);
        Contains(new QualityDialogText(empty, 0, false), "尚无", "未改");
        Console.WriteLine("receipts");
    }

    static void Gestures()
    {
        foreach (var key in new[] { Keys.LButton, Keys.Enter, Keys.Space })
        {
            var gesture = new QualityGesture();
            Check(!gesture.Release(key, true));
            gesture.Press(key, false, false);
            Check(!gesture.Release(key, true));
            gesture.Press(key, true, true);
            Check(!gesture.Release(key, true));
            gesture.Press(key, true, false);
            gesture.Reset();
            Check(!gesture.Release(key, true));
            gesture.Press(key, true, false);
            Check(!gesture.Release(key, false));
            Check(!gesture.Release(key, true));
            gesture.Press(key, true, false);
            Check(!gesture.Release(key == Keys.Space ? Keys.Enter : Keys.Space, true));
            Check(!gesture.Release(key, true));
            gesture.Press(key, true, false);
            Check(gesture.Release(key, true));
            Check(!gesture.Release(key, true));
        }
        foreach (var key in new[] { Keys.None, Keys.RButton, Keys.Escape, Keys.A, Keys.Alt | Keys.Enter })
        {
            var gesture = new QualityGesture();
            gesture.Press(key, true, false);
            Check(!gesture.Release(key, true));
        }
        Console.WriteLine("gestures");
    }

    public static void Main()
    {
        Thread.CurrentThread.CurrentCulture = CultureInfo.GetCultureInfo("ar-EG");
        Compare();
        Time();
        Receipt();
        Gestures();
        Console.WriteLine("checks=" + checks);
    }
}
