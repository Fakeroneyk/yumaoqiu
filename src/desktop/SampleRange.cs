using System;
using System.Globalization;
using System.Text.RegularExpressions;

// Call only after authorizing the current resource. Even a 416 reveals its length.
internal sealed class SampleRange
{
    internal readonly int Status;
    internal readonly long First, Last, Length;
    internal readonly string Headers;

    // HTTP field values may have outer spaces/tabs. Keep the range unit and digits ASCII.
    static readonly Regex Single = new Regex(
        @"\A[ \t]*[bB][yY][tT][eE][sS]=([0-9]*)-([0-9]*)[ \t]*\z");

    SampleRange(int status, long size, long first, long last)
    {
        Status = status;
        First = first;
        Last = last;
        Length = last - first + 1; // inclusive, including the empty [0, -1] for 416
        var culture = CultureInfo.InvariantCulture;
        Headers = "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n" +
                  "Accept-Ranges: bytes\r\nContent-Length: " + Length.ToString(culture);
        if (status == 416)
        {
            Headers += "\r\nContent-Range: bytes */" + size.ToString(culture);
            return;
        }
        Headers += "\r\nContent-Type: video/mp4";
        if (status == 206)
            Headers += String.Format(culture, "\r\nContent-Range: bytes {0}-{1}/{2}", first, last, size);
    }

    static SampleRange Rejected(long size)
    {
        return new SampleRange(416, Math.Max(0, size), 0, -1);
    }

    static bool Number(string text, out long value)
    {
        return long.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out value);
    }

    // Supply every Range field, preserving repeats and empty values. Only [] means absent.
    internal static SampleRange Parse(string[] headers, long size)
    {
        if (size <= 0 || headers == null) return Rejected(size);
        if (headers.Length == 0) return new SampleRange(200, size, 0, size - 1);
        if (headers.Length != 1 || headers[0] == null) return Rejected(size);

        Match range = Single.Match(headers[0]);
        if (!range.Success) return Rejected(size);
        string start = range.Groups[1].Value;
        string end = range.Groups[2].Value;
        if (start.Length == 0)
        {
            long suffix;
            if (!Number(end, out suffix) || suffix == 0) return Rejected(size);
            return new SampleRange(206, size, size - Math.Min(size, suffix), size - 1);
        }

        long first, last = size - 1;
        if (!Number(start, out first) || first >= size) return Rejected(size);
        if (end.Length != 0 && (!Number(end, out last) || last < first)) return Rejected(size);
        return new SampleRange(206, size, first, Math.Min(last, size - 1));
    }
}
