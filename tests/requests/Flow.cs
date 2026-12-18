// Full, local-only chain through the real request, policy, broker, lease,
// and child transfer loop. Only the human decision and I/O target are fixtures.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Windows.Forms;

internal static partial class Flow
{
    static readonly string Archive = new string('a',32), Snapshot = new string('b',64);
    static readonly string Work = Path.Combine(Environment.CurrentDirectory,"工作区");
    static readonly CoachRequest Request = CoachRequest.Probe(Archive,Snapshot,12,4,
        "https://coach.invalid/v1","local-evaluation-1",false,false);
    static readonly CoachRequest Changed = CoachRequest.Probe(Archive,Snapshot,13,4,
        "https://coach.invalid/v1","local-evaluation-1",false,false);
    static int checks;
    static string stageName;

    static void Check(bool test)
    {
        if (!test) throw new Exception("Failed " + stageName + " after " + checks + " checks");
        ++checks;
    }

    static void Await(Func<bool> probe)
    {
        var timer = Stopwatch.StartNew();
        while (!probe())
        {
            if (timer.ElapsedMilliseconds > 5000) throw new TimeoutException();
            Thread.Sleep(5);
        }
    }

    static string Grant(ApprovalBroker broker)
    {
        string id = broker.Preview(Request);
        Check(!String.IsNullOrEmpty(id));
        int calls = 0;
        bool ok = broker.Authorize(id, Request, delegate(CoachRequest actual) {
            calls++;
            return actual.Binding == Request.Binding && actual.CopyBody().SequenceEqual(Request.CopyBody());
        });
        Check(ok && calls == 1);
        return id;
    }

    static SendLease Begin(ApprovalBroker broker)
    {
        string id = Grant(broker);
        var lease = broker.Consume(id,Request);
        Check(lease != null && lease.Valid && !lease.MayHaveSent);
        return lease;
    }

    static void Relax(PrivacyPolicy owner)
    {
        Check(owner.RelaxedGeneration(Archive) < 0);
        owner.RelaxAsync(() => true).GetAwaiter().GetResult();
        Check(owner.RelaxedGeneration(Archive) >= 0);
    }

    // This process takes no write lease on the archive. Signal completion of
    // the synchronous revocation before waiting for the blocked disk append.
    static int Viewer()
    {
        using (var reader = PrivacyPolicy.Open(Work,Archive,true))
        using (var broker = new ApprovalBroker(reader))
        {
            if (reader.RelaxedGeneration(Archive) >= 0 || !String.IsNullOrEmpty(broker.Preview(Request)))
                return 11;
            var pending = reader.TightenAsync();
            if (pending.IsCompleted) return 12;
            Console.WriteLine("revoked");
            Console.Out.Flush();
            var state = pending.GetAwaiter().GetResult();
            return state.Contains("\"saved\":true") && state.Contains("\"enabled\":true") ? 0 : 13;
        }
    }

    static void RevokeFromOtherProcess(MemorySink sink, SendLease lease)
    {
        var start = new ProcessStartInfo(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"Flow.exe"),"reader")
        {
            UseShellExecute=false, CreateNoWindow=true, RedirectStandardOutput=true,
            RedirectStandardError=true, WorkingDirectory=Environment.CurrentDirectory
        };
        start.EnvironmentVariables.Clear();
        foreach (string key in new[]{"SystemRoot","WINDIR","TEMP","TMP","PATH"})
            start.EnvironmentVariables[key] = Environment.GetEnvironmentVariable(key);
        using (var disk = new Mutex(false,new PrivacyStateLog(Work,Archive).DiskKey))
        using (var viewer = new Process { StartInfo = start })
        {
            bool started = false;
            try
            {
                Check(disk.WaitOne(2000));
                try
                {
                    started = viewer.Start();
                    Check(started);
                    var reply = viewer.StandardOutput.ReadLineAsync();
                    Check(reply.Wait(3000) && reply.Result == "revoked");
                    // No polling or broker callback on the main policy here.
                    // The sender must see the new state under its own lock.
                    sink.Release();
                    Await(() => sink.Done);
                    Check(!viewer.HasExited);
                }
                finally { disk.ReleaseMutex(); }
                Check(viewer.WaitForExit(5000) && viewer.ExitCode == 0);
                Check(viewer.StandardError.ReadToEnd().Length == 0);
                Await(() => lease.Finished);
            }
            finally
            {
                if (started && !viewer.HasExited) { viewer.Kill(); viewer.WaitForExit(5000); }
            }
        }
    }

    static void Interrupt(PrivacyPolicy policy, SendStage stage, int prefix, string reason)
    {
        stageName = reason + "-" + stage + "-" + prefix;
        using (var broker = new ApprovalBroker(policy))
        using (var lease = Begin(broker))
        using (var sink = new MemorySink())
        {
            sink.Hold(stage,prefix);
            Check(sink.Start(lease,Request.Binding));
            Await(() => sink.Arrived);
            Check(sink.Count == prefix && sink.Pid > 0 && sink.Pid != Process.GetCurrentProcess().Id);
            if (reason == "viewer") RevokeFromOtherProcess(sink,lease);
            else
            {
                switch (reason)
                {
                    case "cancel": broker.Cancel(); break;
                    case "service": broker.Preview(Changed); break;
                    case "target": sink.ChangeTarget(); break;
                    case "disconnect": sink.Disconnect(); break;
                    case "exit": broker.Dispose(); break;
                    case "owner": policy.TightenAsync().GetAwaiter().GetResult(); break;
                    default: throw new InvalidOperationException();
                }
                sink.Release();
                Await(() => lease.Finished);
            }
            Check(sink.Count == prefix);
            Check(prefix == 0 || sink.Bytes.SequenceEqual(Request.CopyBody().Take(prefix)));
            Check(lease.MayHaveSent == (prefix > 0));
            Check(!broker.Accept(lease,Request));
            Check(sink.Connections <= 1);
            if (stage == SendStage.Resolve || stage == SendStage.Connect) Check(sink.Connections == 0);
            if (reason == "viewer" || reason == "owner")
            {
                Relax(policy);
                Check(!lease.Valid && !broker.Accept(lease,Request));
            }
            Console.WriteLine(stageName + " received=" + sink.Count);
        }
    }

    static void Run()
    {
        Directory.CreateDirectory(Work);
        using (var owner = PrivacyPolicy.Open(Work,Archive,false))
        {
            stageName = "protected";
            using (var broker = new ApprovalBroker(owner))
            {
                Check(String.IsNullOrEmpty(broker.Preview(Request)));
                Relax(owner);
                string rejected = broker.Preview(Request);
                Check(!broker.Authorize(rejected,Request,r => false));
                Check(broker.Consume(rejected,Request) == null);
                var granted = Grant(broker);
                Check(broker.Consume(granted,Changed)==null && broker.Consume(granted,Request)==null);
                granted = Grant(broker);
                owner.TightenAsync().GetAwaiter().GetResult();
                Relax(owner);
                Check(broker.Consume(granted,Request)==null);
            }
            stageName = "complete";
            using (var broker = new ApprovalBroker(owner))
            using (var lease = Begin(broker))
            using (var sink = new MemorySink())
            {
                Check(sink.Start(lease,Request.Binding) && sink.WaitDone());
                Check(sink.Connections == 1 && sink.Calls > 1 && sink.Bytes.SequenceEqual(Request.CopyBody()));
                Check(lease.MayHaveSent && lease.Complete);
                Check(broker.Accept(lease,Request) && !broker.Accept(lease,Request));
                Console.WriteLine("complete received=" + sink.Count);
            }
            foreach (var stage in new[] { SendStage.Resolve, SendStage.Connect, SendStage.Handshake,
                                            SendStage.Writable, SendStage.Reply })
            {
                int prefix = stage == SendStage.Reply ? Request.CopyBody().Length : 0;
                foreach (var reason in new[] { "viewer", "owner", "cancel", "service" })
                    Interrupt(owner,stage,prefix,reason);
            }
            foreach (var reason in new[] { "viewer","owner","cancel","service","target","exit","disconnect" })
                Interrupt(owner,SendStage.Writable,17,reason);
            foreach (int prefix in new[]{0,17})
                foreach (string action in new[]{"swap-cancel","swap-exit","revoke","reject","close"})
                    Overlap(owner,prefix,action);
            foreach (int prefix in new[]{0,17}) ConcurrentDispose(owner,prefix);
        }
        Console.WriteLine("PASS " + checks);
    }

    public static int Main(string[] args)
    {
        try
        {
            if (args.Length != 0) return args.Length == 1 && args[0] == "reader" ? Viewer() : 1;
            Run();
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(stageName + " " + e.GetType().Name + " at " + checks);
            return 2;
        }
    }
}
