using System;
using System.IO;
using System.Text;
using System.Threading;
using System.Diagnostics;

// All file operations are relative to a fresh fixture run, never the real profile.
internal static class Unit
{
    static int checks;
    const string Id = "startup-1";
    const string A = "1234567890abcdef1234567890abcdef";
    const string Valid = "{\"id\":\"startup-1\",\"ok\":true,\"rev\":2,\"result\":{\"archive\":\""+A+"\",\"readOnly\":true,\"recordings\":17}}";
    const string Busy = "{\"id\":\"startup-1\",\"ok\":false,\"error\":\"BUSY\",\"retry\":true,\"hint\":\"busy\"}";

    static void Check(bool success)
    {
        if (!success) throw new Exception("Unexpected result at check " + (checks+1));
        ++checks;
    }

    static void Reject(Action test)
    {
        try { test(); }
        catch (InvalidDataException) { checks++; return; }
        throw new Exception("Invalid value accepted at check " + (checks+1));
    }

    static StatusReply Read(string text)
    {
        return DesktopProtocol.Read(new MemoryStream(Encoding.UTF8.GetBytes(text)), Id);
    }

    // Simulate an open pipe which supplies one byte over the payload limit
    // and then stops writing. No additional read is allowed for a non-CR byte.
    sealed class BoundaryStream : MemoryStream
    {
        internal int ExtraReads;
        internal BoundaryStream(string text) : base(Encoding.UTF8.GetBytes(text)) { }
        public override int Read(byte[] buffer, int offset, int count)
        {
            if (Position == Length) { ExtraReads++; return 0; }
            // Force the final LF into its own Read, even if the requested
            // chunk could otherwise include both terminator bytes.
            int wanted = Length - Position > 1 ? (int)Math.Min(117, Length - Position - 1) : 1;
            return base.Read(buffer, offset, Math.Min(count, wanted));
        }
    }

    static void Wire()
    {
        string origin = "https://studio.invalid/";
        Check(DesktopProtocol.Accepts(origin, origin, "archive.status"));
        Check(DesktopProtocol.Accepts(origin, origin, "ui.ready"));
        foreach (var wrong in new[] { null, "", "data:text/html,hi", origin+"a", origin+"#hash",
            origin+"?f=0", "https://studio.invalid.example/", "http://studio.invalid/" })
        {
            Check(!DesktopProtocol.Accepts(origin, wrong, "archive.status"));
            Check(!DesktopProtocol.Accepts(wrong, origin, "archive.status"));
            Check(DesktopProtocol.Asset("GET",wrong) == null);
        }
        Check(DesktopProtocol.Asset("GET", origin) == "index.html");
        Check(DesktopProtocol.Asset("GET", origin+"app.js") == "app.js");
        Check(DesktopProtocol.Asset("GET", origin+"app.css") == "app.css");
        Check(DesktopProtocol.Asset("POST", origin) == null);
        foreach (var wrong in new[] { null, "", "archive.status ", "archive.status\n", "Archive.Status",
            "ui.ready!", "{\"op\":\"archive.status\"}" })
            Check(!DesktopProtocol.Accepts(origin, origin, wrong));

        var actual = Read(Valid + "\n");
        Check(actual.Ok && actual.ReadOnly && actual.ArchiveId == A && actual.RecordingCount == 17 &&
            actual.Revision == 2 && actual.Json == Valid);
        Check(!Read(Busy + "\n").Ok);
        Check(Read(Valid.Replace("true,\"recordings\"", "false,\"recordings\"")+"\r\n").ReadOnly == false);
        foreach (var bad in new[] {
            "", "\n", Valid, Valid + "\r", Valid + " x\n", "[]\n", "null\n",
            Valid.Replace(A,"abc")+"\n", Valid.Replace(A,A.ToUpperInvariant())+"\n",
            Valid.Replace("true","1")+"\n",Valid.Replace("17","2147483648")+"\n",
            Valid.Replace("17","-1")+"\n", Valid.Replace("17","01")+"\n", Valid.Replace("17","true")+"\n",
            Valid.Replace("17","NaN")+"\n", Valid.Replace("17","1.0")+"\n", Valid.Replace("17","1e4")+"\n",
            Valid.Replace("17","null")+"\n", Valid.Replace("17","[17]")+"\n", "\ufeff"+Valid+"\n",
            Valid.Replace("17","17,\"recordings\":17")+"\n",Valid.Replace("17","17,\"other\":17")+"\n",
            Valid.Replace("17","17,\"\\u0072ecordings\":17")+"\n", Valid.Replace(Id,"unrelated")+"\n",
            Valid.Replace("\"rev\":2","\"rev\":2,\"rev\":2")+"\n",Valid.Replace("\"rev\":2","\"Rev\":2")+"\n",
            Busy.Replace("busy","uncontrolled")+"\n",Busy.Replace("true","false")+"\n",
            Valid.Replace("17",new string('[',50000))+"\n"
        }) Reject(delegate { Read(bad); });
        Reject(delegate { DesktopProtocol.Read(new MemoryStream(new byte[]{0xff,10}), Id); });
        Check(Read(Valid.PadRight(1048576)+"\n").Ok);
        Check(Read(Valid.PadRight(1048576)+"\r\n").Ok);
        Reject(delegate { Read(Valid.PadRight(1048577)+"\n"); });
        Reject(delegate { Read(Valid.PadRight(1048577)+"\r\n"); });
        using (var excess = new BoundaryStream(Valid.PadRight(1048577)))
        {
            Reject(delegate { DesktopProtocol.Read(excess, Id); });
            Check(excess.ExtraReads == 0);
        }
        using (var incomplete = new BoundaryStream(Valid.PadRight(1048576)+"\r"))
        {
            Reject(delegate { DesktopProtocol.Read(incomplete, Id); });
            Check(incomplete.ExtraReads == 1);
        }
        using (var split = new BoundaryStream(Valid.PadRight(1048576)+"\r\n"))
            Check(DesktopProtocol.Read(split, Id).Ok && split.ExtraReads == 0);
    }

    static void Pipes()
    {
        Environment.SetEnvironmentVariable("M0_PRIVATE", "test-only");
        foreach (string mode in new[] { "ok", "denied", "bad-id", "malformed", "lost", "hang" })
        {
            string work = Directory.CreateDirectory("临时 数据 " + mode).FullName;
            File.WriteAllText(Path.Combine(work,"mode.txt"),mode);
            using (var service = new CoreClient(work))
            {
                if (mode == "ok")
                {
                    var status = service.Query();
                    var another = service.Query();
                    Check(status.ArchiveId == A && status.RecordingCount == 17 && status.Json != another.Json);
                }
                if (mode == "denied") Check(!service.Query().Ok);
                if (mode == "bad-id" || mode == "malformed") Reject(delegate { service.Query(); });
                if (mode == "lost")
                {
                    bool failed = false;
                    try { service.Query(); }
                    catch (IOException) { failed = true; }
                    catch (InvalidDataException) { failed = true; }
                    Check(failed);
                }
                if (mode == "hang")
                {
                    var task = System.Threading.Tasks.Task.Run(delegate {
                        try { service.Query(); } catch (Exception) { return true; }
                        return false;
                    });
                    Check(SpinWait.SpinUntil(delegate { return File.Exists(Path.Combine(work,"pid.txt")); },3000));
                    service.Dispose();
                    Check(task.Wait(2500) && task.Result);
                }
            }
            int pid = int.Parse(File.ReadAllText(Path.Combine(work,"pid.txt")));
            try { using (var process = Process.GetProcessById(pid)) Check(process.WaitForExit(1500)); }
            catch (ArgumentException) { checks++; }
            if (mode == "ok") Check(File.Exists(Path.Combine(work,"eof.txt")));
        }
    }

    static void Privacy()
    {
        const string here = "https://studio.invalid/";
        foreach (var command in new[] {"privacy.inspect","privacy.set:on","privacy.set:off"})
        {
            Check(DesktopProtocol.Accepts(here,here,command));
            foreach (var bad in new[] { null, "", here+"?a", here+"frame", "https://studio.invalid.example/" })
            {
                Check(!DesktopProtocol.Accepts(here,bad,command));
                Check(!DesktopProtocol.Accepts(bad,here,command));
            }
        }
        foreach (var bad in new[] { "privacy.set", "privacy.set:off\n", "privacy.set:off:true",
            "privacy.set:on ", "privacy.inspect\0", "privacy.confirm", "PRIVACY.SET:OFF",
            "{\"op\":\"privacy.set:off\",\"accepted\":true}", "privacy.set:off?yes" })
            Check(!DesktopProtocol.Accepts(here,here,bad));
        string good = "{\"type\":\"privacy\",\"enabled\":true,\"generation\":1,\"canRelax\":true," +
            "\"pending\":false,\"saved\":true,\"notice\":\"ready\"}";
        var state = DesktopProtocol.Protection(good);
        Check(state.CanRelax && state.Generation == 1 && state.Enabled && state.Saved && !state.Pending);
        Check(DesktopProtocol.Protection(state.Json).Generation == 1);
        foreach (var bad in new[] { "null", "", good + "[]", good.Replace("privacy","other"),
            good.Replace("ready","other"), good.Replace(":1",":-1"), good.Replace(":1",":1.0"),
            good.Replace(":1",":9007199254740992"), good.Replace(":1",":true"),
            good.Replace("pending\":false","pending\":true"), good.Replace("saved\":true","saved\":false"),
            good.Replace("ready","failed"),
            good.Replace("enabled\":true","enabled\":false"), good.Replace(":1",":1,\"path\":\"private\""),
            good.Replace(":1",":1,\"generation\":2"), good.Replace("\"canRelax\":true,","") })
            Reject(delegate { DesktopProtocol.Protection(bad); });
    }

    static LibraryReply Library(string op, string json)
    {
        return DesktopProtocol.ReadLibrary(
            new MemoryStream(Encoding.ASCII.GetBytes(json + "\n")), A, op);
    }

    static void LibraryTests()
    {
        const string origin = "https://studio.invalid/";
        foreach (string action in new[] { "library.pick", "library.import:managed",
            "library.import:reference", "library.cancel", "library.prev", "library.next" })
        {
            Check(DesktopProtocol.Accepts(origin, origin, action));
            Check(!DesktopProtocol.Accepts(origin + "x", origin, action));
            Check(!DesktopProtocol.Accepts(origin, "file:///", action));
            Check(!DesktopProtocol.Accepts(origin, origin, action + " "));
        }
        foreach (string action in new[] { "library.pick:D:\\x", "library.import", "library.prepare",
            "library.query", "library.cancel:x", "library.progress", "library.import:managed\n" })
            Check(!DesktopProtocol.Accepts(origin, origin, action));
        string local = @"D:\双打 录像\第 1 场.mp4";
        Check(DesktopProtocol.SelectionBody(local) ==
            "{\"path\":\"" + Convert.ToBase64String(Encoding.UTF8.GetBytes(local)) + "\"}");
        // 32,775 UTF-8 bytes encode to exactly 43,700 Base64 characters.
        var limit = new StringBuilder(@"C:\");
        for (int n = 0; n < 128; ++n) limit.Append(new string('a', 253)).Append('\\');
        limit.Append(new string('球', 85)).Append("a.mp4");
        Check(Encoding.UTF8.GetByteCount(limit.ToString()) == 32775);
        Check(DesktopProtocol.SelectionBody(limit.ToString()).Length == 43711);
        foreach (string bad in new[] { null, "", @"\\?\C:\x.mp4", @"\\host\share\x.mov",
            @"C:clip.mp4", @"C:\", @"C:\..\x.mp4", @"C:\.\x.mp4", @"C:\\x.mp4",
            @"C:\x:y.mp4", @"C:\x.mp4.", @"C:\folder \x.mp4", @"C:/x.mp4",
            @"C:\NUL.mp4", @"C:\lpt¹.xyz\x.mp4", "C:\\x\u001f.mp4", "C:\\x\u202e.mp4",
            "C:\\x\ud800.mp4", @"C:\" + new string('x', 252) + ".mp4",
            limit.ToString().Replace("a.mp4", "aa.mp4") })
            Reject(delegate { DesktopProtocol.SelectionBody(bad); });
        string header = "{\"id\":\"" + A + "\",\"ok\":true,\"rev\":2,\"result\":";
        string encoded = Convert.ToBase64String(Encoding.UTF8.GetBytes("挑球.mp4"));
        string file = "{\"name\":\"" + encoded + "\",\"copyBytes\":33554432,\"size\":4194304101,\"free\":5251257665}";
        string selected = header + file + "}";
        Reject(delegate { Library("prepare", selected.Replace("\"copyBytes\":33554432,", "")); });
        Reject(delegate { Library("prepare", selected.Replace("4194304101", "0").Replace("33554432", "0")); });
        foreach (string invalid in new[] { "-1", "0.0", "1e3", "true", "null", "\"0\"", "01",
            "4194304102", "9007199254740992", "1,\"copyBytes\":1" })
            Reject(delegate { Library("prepare", selected.Replace("33554432", invalid)); });
        Check(Library("prepare", selected).Name == "挑球.mp4");
        Check(Library("prepare", selected).Size == 4194304101L);
        foreach (long remaining in new[] { 0L, 33554432L, 4194304101L })
        {
            string number = DesktopProtocol.Integer(remaining);
            var prepared = Library("prepare", selected.Replace("33554432", number));
            Check(prepared.CopyBytes == remaining && prepared.Free == 5251257665L);
            prepared.State = "selected";
            string notice = ImportController.Notification(1, prepared);
            Check(notice.Contains("\"copyBytes\":" + number + ","));
            Check(notice.Contains("\"size\":4194304101,") && notice.Contains("\"free\":5251257665,"));
        }
        string maximum = selected.Replace("4194304101", "9007199254740991")
                                 .Replace("33554432", "9007199254740991");
        Check(Library("prepare", maximum).CopyBytes == 9007199254740991L);
        foreach (string state in new[] { "running", "cancelled", "added", "duplicate", "failed" })
        {
            var other = new LibraryReply { State = state, CopyBytes = 42 };
            Check(ImportController.Notification(2, other).Contains("\"copyBytes\":0,"));
        }
        string path = Convert.ToBase64String(Encoding.UTF8.GetBytes("D:\\private.mp4"));
        foreach (string bad in new[] { selected.Replace(encoded, path), selected.Replace(encoded, "///"),
            selected.Replace(A, "x"), selected.Replace("4194304101","0"), selected.Replace("4194304101","false"),
            selected.Replace("4194304101","4194304101,\"size\":1"), selected.Replace("free","path"),
            selected.Replace("5251257665","9007199254740992"), selected+"{}", selected+" " + selected })
            Reject(delegate { Library("prepare", bad); });
        Reject(delegate { Library("query", selected); });
        string row = "{\"name\":\""+encoded+"\",\"size\":1,\"mode\":\"managed\",\"fingerprint\":\""+
            new string('b',64)+"\"}";
        string list = header+"{\"recordings\":1,\"offset\":0,\"rows\":["+row+"]}}";
        Check(Library("query", list).Rows.Count == 1);
        foreach (string bad in new[] { list.Replace("managed", "custom"), list.Replace("offset\":0","offset\":1"),
            list.Replace("recordings\":1","recordings\":0"), list.Replace(row,row+","+row), list.Replace(encoded,path),
            list.Replace("\"rows\":", "\"copyBytes\":0,\"rows\":"),
            list.Replace("\"size\":1", "\"size\":1,\"copyBytes\":0") })
            Reject(delegate { Library("query", bad); });
        string progress = header + "{\"state\":\"running\",\"phase\":\"verify\",\"done\":9,\"total\":10}}";
        Check(Library("progress", progress).Done == 9);
        foreach (string bad in new[] { progress.Replace(":9", ":11"), progress.Replace("verify","path"),
            progress.Replace("running","added"), progress.Replace("total", "done"),
            progress.Replace("\"total\":10", "\"total\":10,\"copyBytes\":0") })
            Reject(delegate { Library("progress", bad); });
        Check(Library("cancel", header + "{\"state\":\"cancelled\"}}").State == "cancelled");
        Reject(delegate { Library("cancel", header + "{\"state\":\"cancelled\",\"copyBytes\":0}}"); });
        string added = header + "{\"state\":\"added\",\"mode\":\"managed\",\"fingerprint\":\"" +
            new string('c',64) + "\",\"recordings\":1}}";
        Check(Library("import", added).State == "added");
        Reject(delegate { Library("import", added.Replace("\"recordings\":", "\"copyBytes\":0,\"recordings\":")); });
        string err = "{\"id\":\""+A+"\",\"ok\":false,\"error\":\"DENIED\",\"retry\":false,\"hint\":\"expired\"}";
        Check(Library("import", err).Hint == "expired");
        Reject(delegate { Library("prepare", err.Replace("\"retry\"", "\"copyBytes\":0,\"retry\"")); });
        Reject(delegate { Library("import", err.Replace("expired","private")); });
        Reject(delegate { Library("query", err.Replace("false,\"hint", "true,\"hint")); });

        string unverified = "{\"id\":\""+A+"\",\"ok\":false,\"error\":\"UNAVAILABLE\",\"retry\":true,\"hint\":\"unverified\"}";
        foreach (string op in new[] { "prepare", "import", "progress", "cancel" })
        {
            var failure = Library(op, unverified);
            Check(failure.State == "failed" && failure.Hint == "unverified");
            Check(ImportController.Notification(3, failure) ==
                "{\"type\":\"import\",\"seq\":3,\"state\":\"failed\",\"name\":\"\",\"size\":0,\"free\":0," +
                "\"copyBytes\":0,\"mode\":\"\",\"phase\":\"\",\"done\":0,\"total\":0,\"hint\":\"unverified\"}");
            Reject(delegate { Library(op, unverified.Replace("true", "false")); });
            foreach (string code in new[] { "BUSY", "NO_SPACE", "MISSING", "STALE", "DENIED", "INVALID", "CONFLICT" })
                Reject(delegate { Library(op, unverified.Replace("UNAVAILABLE", code)); });
            Reject(delegate { Library(op, unverified.Replace("\"retry\"", "\"copyBytes\":0,\"retry\"")); });
            Reject(delegate { Library(op, unverified.Replace("\"retry\"", "\"hint\":\"unverified\",\"retry\"")); });
        }
        foreach (string op in new[] { "query", "find", "annotate", "inspect", "verify", "locate", "relink" })
            Reject(delegate { Library(op, unverified); });
        Reject(delegate { Library("prepare", selected.Replace("\"rev\"", "\"hint\":\"unverified\",\"rev\"")); });
    }

    static void PickerTests(bool disk)
    {
        foreach (string raw in new[] { @"\\server\share\x.mp4", @"\\?\C:\x.mp4",
            @"C:\..\x.mp4", @"C:\folder\bad:ads", @"C:\con", @"C:/bad", @"C:\\x", "x", @"C:" })
            Reject(delegate { PickerFiles.CheckPath(raw); });
        Check(PickerFiles.CheckPath(@"D:\") == @"D:\");
        Check(PickerFiles.CheckPath(@"C:\a b\录像\") == @"C:\a b\录像");
        Check(!PickerFiles.LocalDevice(@"\Device\Mup\share"));
        Check(!PickerFiles.LocalDevice(@"\??\C:\alias"));
        Check(PickerFiles.LocalDevice(@"\Device\HarddiskVolume12"));
        if (!disk) return;
        var folder = Directory.CreateDirectory("picker");
        Directory.CreateDirectory("picker/第一场");
        File.WriteAllText("picker/隔离 片段.MP4", "test");
        File.WriteAllText("picker/movie.MOV", "test");
        File.WriteAllText("picker/ignored.txt", "test");
        File.WriteAllText("picker/link.lnk", "test");
        string path = folder.FullName;
        var page = PickerFiles.Read(path, CancellationToken.None);
        Check(!page.File && page.Entries.Count == 3);
        Check(page.Entries[0].Folder && page.Entries[0].Name == "第一场");
        Check(PickerFiles.Read(path + @"\隔离 片段.MP4", CancellationToken.None).File);
        Reject(delegate { PickerFiles.Read(path + @"\link.lnk", CancellationToken.None); });
        try { PickerFiles.Read(path, new CancellationToken(true)); throw new Exception("ignored cancellation"); }
        catch (OperationCanceledException) { checks++; }
        folder.MoveTo("picker-moved");
        Check(Directory.Exists("picker-moved"));
    }

    public static int Main(string[] args)
    {
        Wire();
        LibraryTests();
        PickerTests(args.Length == 1 && args[0] == "disk");
        Console.WriteLine("Wire " + checks);
        var profile = Directory.CreateDirectory("profile").FullName;
        string released;
        using (var first = new BrowserSlot(profile))
        {
            using (var next = new BrowserSlot(profile))
            {
                released = next.Name;
                Check(first.Name != next.Name);
            }
            using (var other = new BrowserSlot(profile)) Check(other.Name == released);
        }
        using (var final = new BrowserSlot(profile)) Check(final.Name == "RallyLens-0");
        Pipes();
        Privacy();
        Console.WriteLine("PASS checks " + checks);
        return 0;
    }
}
