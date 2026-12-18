// TEST-106b1 and b3. Synthetic inputs only, no DNS, HTTP or credentials.
using System;
using System.Globalization;
using System.Linq;
using System.Text;

internal static class RequestTests
{
    const string Address = "https://coach.invalid/v1/chat/completions";
    const string Model = "local-evaluation-1";
    static readonly string Archive = new string('a',32), Snapshot = new string('b',64);
    static int checks;

    static void Require(bool condition)
    {
        if (!condition) throw new Exception("Check " + (checks+1));
        ++checks;
    }

    static void Reject(Action action)
    {
        try { action(); }
        catch (ArgumentException e)
        {
            Require(!e.Message.Contains("PRIVATE") && !e.Message.Contains(Archive));
            return;
        }
        throw new Exception("Unexpected approval at check " + (checks+1));
    }

    static CoachRequest Make(string target = Address, string model = Model)
    {
        return CoachRequest.Probe(Archive,Snapshot,10,12,target,model,false,false);
    }

    public static void Main()
    {
        var example = Make();
        Require(example.VerifyBinding());
        // Only the isolated test assembly can deliberately corrupt a
        // request, without adding a setter or mutation API to production.
        var damaged = Make();
        var privateField = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic;
        byte[] internalBody = (byte[])typeof(CoachRequest).GetField("body",privateField).GetValue(damaged);
        internalBody[0] ^= 1;
        Require(!damaged.VerifyBinding());
        damaged = Make();
        typeof(CoachRequest).GetField("Summary",privateField).SetValue(damaged,"changed");
        Require(!damaged.VerifyBinding());
        Require(example.Model == Model && example.Purpose == "连接测试" && example.Endpoint == Address);
        Require(example.ArchiveId == Archive && example.Snapshot == Snapshot);
        Require(example.Configuration == 10 && example.Credential == 12);
        Require(example.Binding.Length == 64 && example.Binding.All(c => "abcdef0123456789".Contains(c)));
        var bytes = example.CopyBody();
        var body = new UTF8Encoding(false,true).GetString(bytes);
        Require(!body.Contains(Archive) && !body.Contains(Snapshot) && !body.Contains("coach.invalid"));
        Require(body.Contains(example.Summary) && body.Contains(example.Model));
        Require(example.Summary.Contains("虚构") && example.Summary.Contains("E1") && example.Summary.Contains("E2"));
        bytes[0] ^= 1;
        Require(!example.CopyBody().SequenceEqual(bytes) && example.CopyBody().SequenceEqual(Make().CopyBody()));
        var previous = CultureInfo.CurrentCulture;
        try
        {
            foreach (string culture in new[] { "zh-CN", "tr-TR", "ar-EG" })
            {
                System.Threading.Thread.CurrentThread.CurrentCulture = new CultureInfo(culture);
                foreach (string raw in new[] { Address, Address+"/", "https://coach.invalid/v1/", "HTTPS://COACH.INVALID:443/v1" })
                {
                    var next = Make(raw);
                    Require(next.Endpoint == Address && next.Binding == example.Binding);
                    Require(next.CopyBody().SequenceEqual(example.CopyBody()));
                }
            }
        }
        finally { System.Threading.Thread.CurrentThread.CurrentCulture = previous; }
        Require(Make("https://other.invalid").Endpoint == "https://other.invalid/chat/completions");
        Require(Make("https://other.invalid:8443/a-b/service/v1/").Endpoint ==
                "https://other.invalid:8443/a-b/service/v1/chat/completions");
        var variants = new[] {
            Make("https://elsewhere.invalid/v1"), Make(Address, "local-evaluation-2"),
            CoachRequest.Probe(Archive,Snapshot,11,12,Address,Model,false,false),
            CoachRequest.Probe(Archive,Snapshot,10,11,Address,Model,false,false),
            CoachRequest.Probe(new string('f',32),Snapshot,10,12,Address,Model,false,false),
            CoachRequest.Probe(Archive,new string('f',64),10,12,Address,Model,false,false),
            Make("https://coach.invalid:8443/v1"), Make("https://coach.invalid/V1")
        };
        Require(variants.Select(item=>item.Binding).Concat(new[]{example.Binding}).Distinct().Count()==9);
        foreach (var bad in new[] {
            null, "", " PRIVATE","https://", "ftp://coach.invalid", "http://coach.invalid",
            "https://PRIVATE@coach.invalid", "https://PRIVATE:PRIVATE@coach.invalid", "https://127.0.0.1",
            "https://[::1]", "https://localhost", "https://api.LOCALHOST", "https://coach.local",
            "https://10.0.0.1", "https://169.254.169.254", "https://172.31.0.1", "https://192.168.9.1",
            "https://2130706433", "https://0177.0.0.1", "https://127.1", "https://0x7f000001",
            "https://[::ffff:7f00:1]", "https://localhost.", "https://coach.invalid:0",
            "https://coach.invalid:0443", "https://coach.invalid:65536", "https://coach.invalid:443:80",
            "https://coach.invalid?", "https://coach.invalid#PRIVATE", "https://coach.invalid?next=PRIVATE",
            "https://coach.invalid/../../PRIVATE", "https://coach.invalid/%2e", "https://coach.invalid//",
            "https://coach.invalid\\PRIVATE", "https://coach.invalid/v1//chat/completions",
            "https://coach.invalid/chat/completions/chat/completions", "https://coach.invalid/chat/completions/again",
            "https://coach.invalid/PRIVATE\n", "https://coach.invalid/\0", "https://coach.invalid/\t",
            "https://coach.invalid.", "https://coаch.invalid", "https://coach。invalid",
            "https://xn--abc.invalid", "https://invalid_label.invalid","https://coach..invalid",
            "https://-coach.invalid", "https://coach-.invalid","https://"+new string('a',64)+".invalid",
            "https://coach.invalid/"+new string('a',251)
        }) Reject(() => Make(bad));
        foreach (string bad in new[]{null,""," cloud", "cloud", "foo:cloud", "bar-cloud",
                "foo.CLOUD", "cloud/bar","../PRIVATE", "foo/../PRIVATE", "a//b","foo\n", "PRIVATE\"",
                "foo\\bar", "通过", new string('x',102)}) Reject(() => Make(Address,bad));
        Reject(() => CoachRequest.Probe(Archive,Snapshot,0,0,Address,Model,true,false));
        Reject(() => CoachRequest.Probe(Archive,Snapshot,0,0,Address,Model,false,true));
        foreach (var bad in new[]{null,"",Archive.ToUpperInvariant(),Archive+"\n",Snapshot,"PRIVATE"})
            Reject(() => CoachRequest.Probe(bad,Snapshot,0,0,Address,Model,false,false));
        foreach (var bad in new[]{null,"",Snapshot.ToUpperInvariant(),Snapshot+"\n",Archive,"PRIVATE"})
            Reject(() => CoachRequest.Probe(Archive,bad,0,0,Address,Model,false,false));
        Reject(() => CoachRequest.Probe(Archive,Snapshot,-1,0,Address,Model,false,false));
        Reject(() => CoachRequest.Probe(Archive,Snapshot,0,-1,Address,Model,false,false));

        foreach (string ok in new[]{"lab/runner:72b", "local-evaluation-1", "net.2-v2:7b_q4", "org/model+v2"})
            Require(Make(Address,ok).Model == ok);
        foreach (string bad in new[]{
            "Q:/training/vault/marker.rlp", "f:/a/v.mp4", "file:/training/vault/marker.mp4",
            "marker@example.invalid", "sk-" + new string('x',40), "lab/SK-proj-" + new string('A',25),
            "org/runner:sk-test", "ghp_"+new string('y',30), "Bearer_123456", "a:b:c", "Q:/v",
            "foo/bar/baz", "file:relative", "C:pass", "x.mp4", "folder/z.RLP", "a.mp4:tag",
            "local/record.MOV", "lab/token_PRIVATE", "run:cloud", "model@", "name..bak",
            "repo/" + Archive, Snapshot, "model-"+Snapshot, "name:", "lab/.file", "a/b/c:tag"
        }) Reject(() => Make(Address,bad));
        foreach (string bad in new[]{"https://coach.invalid/sk-" + new string('z',32),
            "https://coach.invalid/lab/marker.rlp", "https://coach.invalid/"+Archive,
            "https://coach.invalid/private.mp4", "https://sk-PRIVATE.coach.invalid",
            "https://"+Snapshot.Substring(0,62)+".invalid"})
            Reject(() => Make(bad));
        // A credential label and its value can straddle a model tag,
        // namespace or service path separator. Check the unsplit spelling.
        foreach (string prefix in new[]{"API-Key:", "api_key:", "secret:", "access_token:",
               "token:", "bearer:", "org/api-key:", "api-key-", "secret_", "token.",
               "access_token/", "token/", "lab/token:", "bearer+", "APIKEY+"})
            Reject(() => Make(Address,prefix+"PRIVATE"));
        foreach (string path in new[]{"/secret/PRIVATE", "/v1/api_key/PRIVATE", "/v1/token/PRIVATE"})
            Reject(() => Make("https://coach.invalid"+path));
        Reject(() => Make("https://api-key.PRIVATE.invalid"));
        Require(Make(Address,"lab/runner:release-2").Model == "lab/runner:release-2");
        Require(Make(Address,"lab/runner-v1").Model == "lab/runner-v1");
        var eight = Enumerable.Repeat(NetOutcome.Over,8).ToArray();
        Require(ProbeSummary.Format(8,0,eight).Contains("E8"));
        Reject(() => ProbeSummary.Format(7,0,eight));
        Reject(() => ProbeSummary.Format(9,0,Enumerable.Repeat(NetOutcome.Over,9).ToArray()));
        Reject(() => ProbeSummary.Format(0,-1,eight));
        Reject(() => ProbeSummary.Format(0,1,new[]{(NetOutcome)7}));
        Reject(() => ProbeSummary.Format(0,0,null));
        Console.WriteLine(Convert.ToBase64String(example.CopyBody()));
        Console.WriteLine(checks);
    }
}
