using System;
using System.Collections.Generic;
using System.Globalization;
using System.Threading;

// Only arithmetic and the headers passed to WebView2. No window, file or media stream.
internal static class RangeTests
{
    const long Large = 5000000001L;
    static int checks;

    static void Expect(long size, string[] fields, int status, long first, long last)
    {
        SampleRange result = SampleRange.Parse(fields, size);
        long length = last - first + 1;
        if (result.Status != status || result.First != first || result.Last != last ||
            result.Length != length)
            throw new Exception("extent");

        var headers = new HashSet<string>(StringComparer.Ordinal)
        {
            "Accept-Ranges: bytes",
            "Cache-Control: no-store",
            "X-Content-Type-Options: nosniff",
            "Content-Length: " + length.ToString(CultureInfo.InvariantCulture)
        };
        if (status == 416)
            headers.Add("Content-Range: bytes */" + Math.Max(0, size).ToString(CultureInfo.InvariantCulture));
        else
        {
            headers.Add("Content-Type: video/mp4");
            if (status == 206)
                headers.Add(String.Format(CultureInfo.InvariantCulture,
                                          "Content-Range: bytes {0}-{1}/{2}", first, last, size));
        }
        foreach (string entry in result.Headers.Split(new[] { "\r\n" }, StringSplitOptions.None))
            if (!headers.Remove(entry)) throw new Exception("unexpected header");
        if (headers.Count != 0) throw new Exception("missing header");
        checks++;
    }

    static void Cases()
    {
        var absent = new string[0];
        Expect(Large, absent, 200, 0, Large - 1);
        Expect(long.MaxValue, absent, 200, 0, long.MaxValue - 1);
        Expect(1, new[] { "bytes=0-0" }, 206, 0, 0);
        Expect(Large, new[] { "bytes=0-0" }, 206, 0, 0);
        Expect(Large, new[] { "bytes=5000000000-" }, 206, Large - 1, Large - 1);
        Expect(Large, new[] { "bytes=-1" }, 206, Large - 1, Large - 1);
        Expect(Large, new[] { "bytes=262143-262144" }, 206, 262143, 262144);
        Expect(Large, new[] { "bytes=4294967295-4294967296" }, 206, 4294967295L, 4294967296L);
        Expect(Large, new[] { "bytes=4294967296-" }, 206, 4294967296L, Large - 1);
        Expect(Large, new[] { "bytes=-4294967296" }, 206, Large - 4294967296L, Large - 1);
        Expect(Large, new[] { "bytes=2-9223372036854775807" }, 206, 2, Large - 1);
        Expect(Large, new[] { "bytes=-9223372036854775807" }, 206, 0, Large - 1);
        Expect(long.MaxValue, new[] { "bytes=0-" }, 206, 0, long.MaxValue - 1);
        Expect(long.MaxValue, new[] { "bytes=-9223372036854775807" }, 206, 0, long.MaxValue - 1);
        Expect(long.MaxValue, new[] { "bytes=9223372036854775806-9223372036854775807" },
               206, long.MaxValue - 1, long.MaxValue - 1);
        Expect(3, new[] { "\t ByTeS=00001-00002 \t" }, 206, 1, 2);
        Expect(3, new[] { "bytes=-00002" }, 206, 1, 2);
        Expect(0, absent, 416, 0, -1);
        Expect(0, new[] { "bytes=-1" }, 416, 0, -1);
        Expect(long.MinValue, absent, 416, 0, -1);
        Expect(Large, null, 416, 0, -1);
        Expect(Large, new[] { "bytes=0-", "bytes=0-" }, 416, 0, -1);
        Expect(Large, new[] { "bytes=0-1", "bytes=2-3" }, 416, 0, -1);
        Expect(Large, new[] { "", "bytes=0-" }, 416, 0, -1);
        foreach (string value in new[]
        {
            null, "", " \t", "bytes", "bytes=", "bytes=-", "bytes=0", "bytes=-0", "bytes=-00",
            "bytes=2-1", "bytes=5000000001-", "bytes=5000000001-5000000002", "bytes=1-2,3-4",
            "bytes=0-,", "bytes=0-, bytes=1-", "bytes=--1", "bytes=-1-2", "bytes=1--2",
            "bytes=+1-", "bytes=1-+2", "bytes=-+1", "bytes=1.0-", "bytes=0x0-1", "bytes=1e2-",
            "items=0-", "bytes =0-", "bytes= 0-", "bytes=0 -1", "bytes=0- 1", "bytes=0-\t1",
            "bytes=０-１", "bytes=٠-١", "byteſ=0-", "\u00a0bytes=1-", "bytes=0-\u00a0",
            "bytes=0-1\0", "bytes=1\0-", "bytes=0-1\n", "bytes=0-\r\nOther: test",
            "bytes=9223372036854775808-", "bytes=0-9223372036854775808",
            "bytes=-9223372036854775808", "bytes=-" + new string('9', 65536)
        })
            Expect(Large, new[] { value }, 416, 0, -1);
    }

    static int Main()
    {
        try
        {
            Thread.CurrentThread.CurrentCulture = new CultureInfo("tr-TR");
            Cases();
            int fixedCount = checks;
            // Each line carries one independent Python slice calculation.
            string line;
            while ((line = Console.ReadLine()) != null)
            {
                string[] row = line.Split('\t');
                if (row.Length != 5) throw new Exception("input");
                Expect(long.Parse(row[0], CultureInfo.InvariantCulture), new[] { row[1] },
                       int.Parse(row[2], CultureInfo.InvariantCulture),
                       long.Parse(row[3], CultureInfo.InvariantCulture),
                       long.Parse(row[4], CultureInfo.InvariantCulture));
            }
            Console.WriteLine("fixed={0} random={1}", fixedCount, checks - fixedCount);
            return 0;
        }
        catch (Exception)
        {
            Console.WriteLine("failed={0}", checks + 1);
            return 1;
        }
    }
}
