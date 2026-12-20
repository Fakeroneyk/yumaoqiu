using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;

// The renderer can nominate one live selection. There is deliberately no
// renderer command for approving, writing or discarding a pending record.
internal sealed class QualityAction
{
    internal readonly string Kind;
    internal readonly int Sequence;
    internal int Generation, Parent, Sample, Index;
    internal bool Motion;
    internal string[] Answers;
    readonly string command;

    QualityAction(string message, string kind, int sequence)
    {
        command = message;
        Kind = kind;
        Sequence = sequence;
    }

    // All legal requests use ASCII letters, digits, periods, colons and commas.
    // The value is read using a fixed script. Never inject a caller's string.
    internal bool PageMatches(string json) { return json == "\"" + command + "\""; }

    static bool Number(string s, out int result, int low = 1, int high = Int32.MaxValue)
    {
        return Int32.TryParse(s, NumberStyles.None, CultureInfo.InvariantCulture, out result) &&
            result >= low && result <= high && DesktopProtocol.Integer(result) == s;
    }

    internal static QualityAction Parse(string text)
    {
        if (text == null || text.Length > 100 || !text.StartsWith("quality.",StringComparison.Ordinal)) return null;
        var fields = text.Split(':');
        int seq;
        if (fields.Length < 2 || !Number(fields[1],out seq)) return null;
        var input = new QualityAction(text,fields[0].Substring(8),seq);
        switch (input.Kind)
        {
            case "cancel": case "received": case "conflict": case "lookup":
                if (fields.Length != 2) return null;
                break;
            case "restore":
                if (fields.Length != 4 || !Number(fields[2],out input.Parent) ||
                    !Number(fields[3],out input.Index,0,19)) return null;
                break;
            case "preview":
                if (fields.Length != 7 || !Number(fields[2],out input.Sample) ||
                    !Number(fields[3],out input.Parent) || input.Parent >= input.Sample ||
                    !Number(fields[4],out input.Generation)) return null;
                input.Answers = fields[5].Split(',');
                if (input.Answers.Length != 4 || !Array.Exists(input.Answers,a => a != "keep") ||
                    Array.Exists(input.Answers,a => a != "keep" && a != "unknown" && a != "good" && a != "adjust"))
                    return null;
                input.Motion = input.Answers[3] == "good" || input.Answers[3] == "adjust";
                if (fields[6] != (input.Motion ? "1" : "0")) return null;
                break;
            default: return null;
        }
        return input;
    }
}

// A receipt can refer to an older revision. Compare its actual event against
// the stored request without walking the entire archive or rounding a PTS.
internal sealed class QualityProof
{
    internal long Current { get; private set; }
    internal HistoryRow Target { get; private set; }

    static void ValidatePage(HistoryPage page, StatusReply status, QualityOutcome item, int offset)
    {
        if (page == null || !page.Supported || page.Hint != null || page.Total < 0) throw new InvalidDataException();
        page.Validate(status.Revision,item.Clip,offset);
        foreach (var row in page.Rows)
        {
            row.Validate();
            if (!row.BelongsTo(status,item.Fingerprint) || row.Source.Page != page ||
                row.Source.Offset != offset || !item.Clip.Same(row.Source.Filter)) throw new InvalidDataException();
        }
    }

    static HistoryRow Find(HistoryPage head, StatusReply status, QualityOutcome item,
                           long version, Func<int,HistoryPage> read)
    {
        if (head.Rows.Count == 0 || version < 2 || version > head.Rows[0].Version)
            throw new InvalidDataException();
        long low = 1, high = Math.Min((head.Total - 1) / 20, Int32.MaxValue / 20);
        var page = head;
        while (true)
        {
            var row = page.Rows.Find(r => r.Version == version);
            if (row != null)
            {
                if (page != head) head.CheckRestore(row);
                return row;
            }
            if (low > high) throw new InvalidDataException();
            long next = low + (high-low)/2;
            int offset = (int)(next*20);
            page = read(offset);
            if (page.Total != head.Total || page.Rows.Count == 0) throw new InvalidDataException();
            if (version > page.Rows[0].Version) high = next-1;
            else if (version < page.Rows[page.Rows.Count-1].Version) low = next+1;
            else low = high+1;
        }
    }

    internal static QualityProof Read(QualityOutcome item, StatusReply status, Func<int,HistoryPage> read)
    {
        if ((item.State != "saved" && item.State != "absent") || !status.Ok || status.Revision < item.Revision)
            throw new InvalidDataException();
        var pages = new SortedDictionary<int,HistoryPage>();
        Func<int,HistoryPage> fetch = offset => {
            HistoryPage page;
            if (!pages.TryGetValue(offset,out page))
            {
                page = read(offset);
                ValidatePage(page,status,item,offset);
                pages.Add(offset,page);
            }
            return page;
        };
        var head = fetch(0);
        var proof = new QualityProof { Current = head.Total == 0 ? 0 : head.Rows[0].Version };
        if (proof.Current < item.Version) throw new InvalidDataException();
        HistoryRow previous = null;
        if (item.Version != 0)
        {
            previous = Find(head,status,item,item.Version,fetch);
            var page = previous.Source;
            int index = page.Page.Rows.IndexOf(previous);
            if (index > 0)
            {
                if (page.Page.Rows[index-1].Version <= item.BaseRevision) throw new InvalidDataException();
            }
            else if (page.Offset != 0)
            {
                var newer = fetch(page.Offset-20);
                if (newer.Rows.Count != 20 || newer.Rows[19].Version <= item.BaseRevision)
                    throw new InvalidDataException();
            }
        }
        else if (head.Total != 0)
        {
            long offset = (head.Total-1)/20*20;
            if (offset > Int32.MaxValue) throw new InvalidDataException();
            var oldest = fetch((int)offset);
            if (oldest.Total != head.Total || oldest.Rows.Count == 0 ||
                oldest.Rows[oldest.Rows.Count-1].Version <= item.BaseRevision) throw new InvalidDataException();
        }
        var choices = item.Choices;
        if (item.Restore != 0)
        {
            proof.Target = Find(head,status,item,item.Restore,fetch);
            for (int i = 0; i < choices.Length; i++)
                if (proof.Target.Answers[i] != choices[i]) throw new InvalidDataException();
        }
        if (item.State == "saved")
        {
            var saved = Find(head,status,item,item.Revision,fetch);
            if (saved.Previous != item.Version || saved.Restore != item.Restore) throw new InvalidDataException();
            if (previous != null) saved.CheckPrevious(previous);
            for (int i = 0; i < choices.Length; i++)
            {
                if (choices[i] == "keep")
                {
                    if (saved.Answers[i] != (previous == null ? "unknown" : previous.Answers[i]) ||
                        saved.Origins[i] != (previous == null ? 0 : previous.Origins[i])) throw new InvalidDataException();
                    continue;
                }
                long origin = proof.Target != null ? proof.Target.Origins[i] :
                    choices[i] == "unknown" ? 0 : item.Revision;
                if (saved.Answers[i] != choices[i] || saved.Origins[i] != origin)
                    throw new InvalidDataException();
            }
        }
        if (head.Total != 0) HistoryPage.CheckReadPages(pages,status.Revision,item.Clip);
        return proof;
    }
}
