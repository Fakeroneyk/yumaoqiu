using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;

internal static class LeaseTests
{
    const string Archive = "1234567890abcdef1234567890abcdef";
    static readonly string Binding = new string('a', 64);
    static readonly byte[] Body = Enumerable.Range(0, 303).Select(i => (byte)(i % 199)).ToArray();
    static readonly string Work = Environment.CurrentDirectory;
    static int checks;

    static void Check(bool pass)
    {
        ++checks;
        if (!pass) throw new Exception("check " + checks);
    }

    static long Deadline(int milliseconds)
    {
        return Stopwatch.GetTimestamp() + milliseconds * Stopwatch.Frequency / 1000;
    }

    static SendLease Make(PrivacyPolicy policy, int milliseconds = 9000)
    {
        long generation = policy.RelaxedGeneration(Archive);
        byte[] bytes = (byte[])Body.Clone();
        var lease = SendLease.Create(policy, Archive, generation, Deadline(milliseconds), bytes, Binding);
        Array.Clear(bytes, 0, bytes.Length);
        Check(lease != null && lease.Valid && !lease.Complete && !lease.MayHaveSent);
        return lease;
    }

    static void Relax(PrivacyPolicy policy)
    {
        Check(policy.RelaxAsync(() => true).Result.Contains("\"enabled\":false"));
        Check(policy.RelaxedGeneration(Archive) > 0);
    }

    static void Reader()
    {
        var info = new ProcessStartInfo(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "Reader.exe"),
            "\"" + Work + "\" " + Archive + " reader") {
            CreateNoWindow = true, UseShellExecute = false, RedirectStandardInput = true,
            RedirectStandardOutput = true, RedirectStandardError = true
        };
        using (Process p = Process.Start(info))
        {
            p.StandardInput.WriteLine("on");
            p.StandardInput.Close();
            Check(p.WaitForExit(3500) && p.ExitCode == 0);
            Check(p.StandardOutput.ReadToEnd().Contains("\"notice\":\"changed\""));
            Check(String.IsNullOrEmpty(p.StandardError.ReadToEnd()));
        }
    }

    static void Wait(Func<bool> predicate)
    {
        var watch = Stopwatch.StartNew();
        while (!predicate() && watch.ElapsedMilliseconds < 3500) Thread.Sleep(5);
        Check(predicate());
    }

    static void Invalid(PrivacyPolicy policy)
    {
        Check(policy.RelaxedGeneration(Archive) == -1);
        Check(SendLease.Create(policy, Archive, 1, Deadline(9000), Body, Binding) == null);
        Relax(policy);
        long g = policy.RelaxedGeneration(Archive);
        using (var r = PrivacyPolicy.Open(Work, Archive, true))
        {
            Check(r.RelaxedGeneration(Archive) == -1);
            Check(SendLease.Create(r, Archive, g, Deadline(9000), Body, Binding) == null);
        }
        string wrong = new string('c', 32);
        Check(policy.RelaxedGeneration(wrong) == -1);
        Check(SendLease.Create(policy, wrong, g, Deadline(9000), Body, Binding) == null);
        Check(SendLease.Create(policy, Archive, g-1, Deadline(9000), Body, Binding) == null);
        Check(SendLease.Create(policy, Archive, g, Deadline(0), Body, Binding) == null);
        Check(SendLease.Create(policy, Archive, g, Deadline(301000), Body, Binding) == null);
        Check(SendLease.Create(policy, Archive, g, Deadline(9000), null, Binding) == null);
        Check(SendLease.Create(policy, Archive, g, Deadline(9000), new byte[0], Binding) == null);
        Check(SendLease.Create(policy, Archive, g, Deadline(9000), new byte[65537], Binding) == null);
        Check(SendLease.Create(policy, Archive, g, Deadline(9000), Body, "bad") == null);
        using (var lease = Make(policy))
        {
            Check(!lease.Start("../Worker.exe", Work, new byte[32]));
            Check(!lease.Valid && !lease.MayHaveSent);
        }
        using (var lease = Make(policy))
        {
            Check(!lease.Start("Worker.exe", Work, new byte[32]));
            Check(!lease.Valid && !lease.MayHaveSent);
        }
        using (var lease = Make(policy))
        using (var sink = new MemorySink())
        {
            File.WriteAllBytes(Path.Combine(Work, "privacy", Archive + ".rlp"), new byte[1]);
            Check(!sink.Start(lease, Binding));
            Check(policy.RelaxedGeneration(Archive) == -1 && sink.Count == 0 && sink.Connections == 0);
        }
        policy.Dispose();
        Check(policy.RelaxedGeneration(Archive) == -1);
    }

    static void Success(PrivacyPolicy policy)
    {
        using (var lease = Make(policy))
        using (var sink = new MemorySink())
        {
            int launched = 0;
            Parallel.For(0, 8, delegate(int i)
            {
                if (sink.Start(lease, Binding)) Interlocked.Increment(ref launched);
            });
            Check(launched == 1 && sink.WaitDone());
            Check(lease.Valid && lease.Complete && lease.MayHaveSent);
            Check(lease.Outcome == SendOutcome.Completed && sink.Connections == 1);
            Check(sink.Count == Body.Length && sink.Bytes.SequenceEqual(Body) && sink.Calls > 1);
            int accepted = 0;
            Parallel.For(0, 8, delegate(int i)
            {
                if (lease.TryAccept()) Interlocked.Increment(ref accepted);
            });
            Check(accepted == 1 && !lease.TryAccept() && !lease.Valid);
            Check(!sink.Start(lease, Binding));
        }
    }

    static void BeforeStart(PrivacyPolicy policy)
    {
        using (var lease = Make(policy))
        using (var sink = new MemorySink())
        {
            lease.Cancel();
            lease.Cancel();
            Check(!lease.Valid && !sink.Start(lease, Binding) && !lease.MayHaveSent);
            Check(sink.Connections == 0 && sink.Count == 0);
        }
        using (var lease = Make(policy))
        using (var sink = new MemorySink())
        {
            Reader();
            Relax(policy);
            Check(!lease.Valid && !sink.Start(lease, Binding) && sink.Connections == 0);
        }
        using (var lease = Make(policy))
        using (var sink = new MemorySink())
        {
            Check(sink.Start(lease, new string('b', 64)) && sink.WaitDone());
            Check(!lease.Valid && !lease.MayHaveSent && sink.Connections == 0 && sink.Count == 0);
        }
    }

    static void Late(PrivacyPolicy policy)
    {
        using (var lease = Make(policy))
        using (var sink = new MemorySink())
        {
            Check(sink.Start(lease, Binding) && sink.WaitDone() && lease.Complete);
            Reader();
            Relax(policy);
            Check(lease.MayHaveSent && !lease.Valid && !lease.TryAccept());
            Check(!lease.TryAccept() && !sink.Start(lease, Binding));
        }
    }

    static void ShortWrites(PrivacyPolicy policy)
    {
        for (int mode = 1; mode <= 3; ++mode)
        using (var lease = Make(policy))
        using (var sink = new MemorySink())
        {
            sink.FailedWrite(mode);
            Check(sink.Start(lease, Binding) && sink.WaitDone());
            Check(lease.MayHaveSent && !sink.Start(lease, Binding));
            if (mode == 1)
                Check(lease.Complete && sink.Bytes.SequenceEqual(Body) && lease.TryAccept());
            else
                Check(!lease.Valid && !lease.Complete && sink.Calls == 1 && !lease.TryAccept());
        }
    }

    static object Field(SendLease lease, string name)
    {
        return typeof(SendLease).GetField(name, BindingFlags.Instance | BindingFlags.NonPublic).GetValue(lease);
    }

    static void Abandon()
    {
        string name = @"Global\" + new PrivacyStateLog(Work, Archive).Key + ".state";
        using (var gate = Mutex.OpenExisting(name))
        {
            // Simulate a thread exiting mid-transition. Keep the owning
            // process alive so host death does not mask abandonment.
            bool held = false;
            var thread = new Thread(delegate() { held = gate.WaitOne(1000); });
            thread.Start();
            thread.Join();
            Check(held);
        }
    }

    static void Abandoned(PrivacyPolicy policy, string first, int prefix)
    {
        using (var lease = Make(policy))
        using (var other = Make(policy))
        using (var sink = new MemorySink())
        {
            if (first == "worker")
            {
                sink.HoldBinding(prefix);
                Check(sink.Start(lease, Binding));
                Wait(() => sink.Arrived);
                // All host-side observers of this worker need this lock.
                // Leave only the child to receive WAIT_ABANDONED first.
                lock (Field(lease, "sync"))
                {
                    Abandon();
                    Wait(() => lease.Finished);
                    int code;
                    Check(SendProcess.GetExitCodeProcess((SafeFileHandle)Field(lease, "process"), out code));
                    Check(code == 5);
                }
                sink.Release();
            }
            else
            {
                Abandon();
                switch (first)
                {
                    case "policy": Check(policy.RelaxedGeneration(Archive) == -1); break;
                    case "outcome": Check(lease.Outcome != SendOutcome.Completed); break;
                    case "accept": Check(!lease.TryAccept()); break;
                    case "cancel": lease.Cancel(); break;
                    default: throw new InvalidOperationException();
                }
            }
            Check(policy.RelaxedGeneration(Archive) == -1);
            Check(policy.Inspect().Contains("\"saved\":false"));
            Check(!lease.Valid && !lease.TryAccept() && !other.Valid);
            Check(!sink.Start(other, Binding));
            Check(sink.Count == prefix && lease.MayHaveSent == (prefix > 0));
            Check(policy.TightenAsync().Result.Contains("\"saved\":true"));
            Relax(policy);
            Check(!lease.Valid && !other.Valid);
            using (var fresh = Make(policy)) Check(fresh.Valid);
        }
    }

    static void Barrier(PrivacyPolicy policy, SendStage stage, int after, string action)
    {
        using (var lease = Make(policy, action == "expire" ? 950 : 9000))
        using (var sink = new MemorySink())
        {
            if (action == "binding-corrupt") sink.HoldBinding(after);
            else sink.Hold(stage, after);
            if (action == "stalled" || action == "kill-parent-stalled") sink.BlockAdapter();
            if (action == "startup" || action == "kill-parent-startup") sink.BlockStartup();
            Check(sink.Start(lease, Binding));
            Wait(() => sink.Arrived);
            int bytes = stage == SendStage.Reply ? Body.Length : after;
            Check(sink.Count == bytes && !lease.Complete && lease.MayHaveSent == (bytes != 0));
            switch (action)
            {
                case "reader": Reader(); break;
                case "owner": policy.TightenAsync().Wait(); break;
                case "cancel": lease.Cancel(); break;
                case "dispose": lease.Dispose(); break;
                case "off": policy.Dispose(); break;
                case "reopen": Reader(); Relax(policy); break;
                case "switch": sink.ChangeTarget(); break;
                case "disconnect": sink.Disconnect(); break;
                case "startup": case "stalled":
                    var stop = Stopwatch.StartNew();
                    lease.Cancel();
                    Check(stop.ElapsedMilliseconds < 200);
                    Wait(() => lease.Finished);
                    Check(stop.ElapsedMilliseconds < 2200);
                    break;
                case "corrupt": case "binding-corrupt":
                    File.WriteAllBytes(Path.Combine(Work, "privacy", Archive + ".rlp"), new byte[] {1});
                    sink.Release();
                    break;
                case "expire": break;
                case "kill-child":
                    using (Process process = Process.GetProcessById(sink.Pid)) process.Kill();
                    Wait(() => lease.Finished);
                    break;
                case "kill-parent": case "kill-parent-startup": case "kill-parent-stalled":
                    var child = (SafeFileHandle)Field(lease, "process");
                    Console.WriteLine(sink.Tag + " " + child.DangerousGetHandle().ToInt64());
                    Console.Out.Flush();
                    Console.ReadLine();
                    throw new Exception("unexpected parent input");
                default: throw new ArgumentOutOfRangeException();
            }
            if (action != "kill-child" && action != "stalled" && action != "startup") Check(sink.WaitDone());
            sink.Release();
            Check(!lease.Valid && !lease.TryAccept() && !lease.Complete);
            Check(lease.MayHaveSent == (bytes > 0) && sink.Count == bytes);
            Check(sink.Bytes.SequenceEqual(Body.Take(bytes)));
            Check(!sink.Start(lease, Binding));
            if (stage == SendStage.Resolve || stage == SendStage.Connect)
                Check(sink.Connections == 0);
            if (action == "expire") Check(lease.Outcome == SendOutcome.Expired);
            if (action == "cancel") Check(lease.Outcome == SendOutcome.Cancelled);
            if (action == "disconnect") Check(lease.Outcome == SendOutcome.Failed);
        }
    }

    static int Main(string[] args)
    {
        try
        {
            Environment.SetEnvironmentVariable("RL_TEST_PARENT_ONLY", "not-in-child");
            using (var policy = PrivacyPolicy.Open(Work, Archive, false))
            {
                if (args[0] == "invalid") Invalid(policy);
                else
                {
                    Relax(policy);
                    switch (args[0])
                    {
                        case "success": Success(policy); break;
                        case "before": BeforeStart(policy); break;
                        case "late": Late(policy); break;
                        case "short": ShortWrites(policy); break;
                        case "abandon": Abandoned(policy, args[1], Int32.Parse(args[2])); break;
                        default: Barrier(policy, (SendStage)Enum.Parse(typeof(SendStage), args[1]),
                                         Int32.Parse(args[2]), args[0]); break;
                    }
                }
            }
            Console.WriteLine(checks);
            return 0;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("failed after " + checks + " checks " + ex.GetType().Name);
            return 1;
        }
    }
}
