using System;
using System.Diagnostics;
using System.Linq;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;

internal static class Unit
{
    static void Check(bool ok, string name) { Fixture.Check(ok, name); }

    static void Denials()
    {
        var request = Fixture.Request();
        var policy = new PrivacyPolicy { Generation = -1 };
        using (var broker = new ApprovalBroker(policy))
        {
            int prompts = 0;
            Func<CoachRequest,bool> yes = input => { prompts++; return true; };
            Check(broker.Preview(request) == null && broker.Preview(null) == null, "default deny");
            policy.Generation = 0;
            Check(broker.Preview(request) == null, "uninitialized generation");
            policy.Generation = 8;
            Check(broker.Preview(Fixture.Request(archive:'e')) == null, "foreign archive");
            Check(!broker.Authorize(null, request, yes) && !broker.Authorize("", request, yes) &&
                  broker.Consume(null, request) == null && !broker.Accept(null, request), "missing preview");
            var id = broker.Preview(request);
            Check(!broker.Authorize(id+"x", request, yes) &&
                  !broker.Authorize(id, request, yes), "mismatched preview burned");
            id = broker.Preview(request);
            Check(!broker.Authorize(id, null, yes) && !broker.Authorize(id, request, yes), "no current");
            id = broker.Preview(request);
            policy.Generation++;
            Check(!broker.Authorize(id, request, yes), "generation changed before prompt");
            Check(prompts == 0, "no invalid prompt");
            foreach (var callback in new Func<CoachRequest,bool>[] {
                null, input => false, input => { throw new InvalidOperationException(); },
                input => { policy.Generation++; return true; },
                input => { broker.Cancel(); return true; }
            })
            {
                id = broker.Preview(request);
                Check(!broker.Authorize(id, request, callback) && !broker.Authorize(id, request, yes)
                      && broker.Consume(id, request) == null, "refusal or cancellation is final");
            }
            id = Fixture.Grant(broker, request);
            Check(broker.Consume(id+"x", request) == null && broker.Consume(id, request) == null,
                  "wrong id at consumption");
            id = Fixture.Grant(broker, request);
            policy.Generation++;
            Check(broker.Consume(id, request) == null, "old generation");
            id = Fixture.Grant(broker, request);
            broker.Cancel();
            Check(broker.Consume(id, request) == null, "cancel before creation");
            Check(policy.Creations == 0, "no send attempts on invalid inputs");
            id = Fixture.Grant(broker, request);
            policy.Creating = () => { throw new InvalidOperationException(); };
            Check(broker.Consume(id, request) == null && broker.Consume(id, request) == null,
                  "failed creation cannot retry");
            policy.Creating = null;
            policy.Inspect = () => { throw new InvalidOperationException(); };
            Check(broker.Preview(request) == null, "policy exception");
        }
    }

    static void Binding()
    {
        var request = Fixture.Request();
        var policy = new PrivacyPolicy();
        using (var broker = new ApprovalBroker(policy))
        {
            foreach (var other in new[] {
                Fixture.Request("https://second.invalid/v1"), Fixture.Request(model:"local-evaluation-2"),
                Fixture.Request(configuration:18), Fixture.Request(credential:3),
                Fixture.Request(archive:'c'), Fixture.Request(snapshot:'d')
            })
            {
                var id = broker.Preview(request);
                bool called = false;
                Check(!broker.Authorize(id, other, x => { called = true; return true; }) && !called &&
                      !broker.Authorize(id, request, Fixture.Yes), "confirmed context mismatch");
                id = Fixture.Grant(broker, request);
                Check(broker.Consume(id, other) == null && broker.Consume(id, request) == null,
                      "changed before claim");
                id = Fixture.Grant(broker, request);
                using (var lease = broker.Consume(id, request))
                {
                    lease.Complete = lease.MayHaveSent = true;
                    Check(!broker.Accept(lease, other) && lease.Cancelled && !broker.Accept(lease, request),
                          "changed before acceptance");
                }
            }
            var altered = Fixture.Request();
            var field = typeof(CoachRequest).GetField("body",BindingFlags.NonPublic|BindingFlags.Instance);
            var tamper = (byte[])field.GetValue(altered);
            var token = Fixture.Grant(broker, altered);
            tamper[0] ^= 1;
            Check(broker.Consume(token, altered) == null && broker.Preview(altered) == null,
                  "recompute even on same reference");
            tamper[0] ^= 1;
            token = broker.Preview(altered);
            Check(!broker.Authorize(token, altered, x => { tamper[0] ^= 1; return true; }),
                  "changed during confirmation");
        }
    }

    static void Concurrency()
    {
        var request = Fixture.Request();
        var policy = new PrivacyPolicy();
        using (var broker = new ApprovalBroker(policy))
        {
            int prompts = 0, granted = 0, accepted = 0;
            var id = broker.Preview(request);
            long first = Stopwatch.GetTimestamp();
            Parallel.For(0, 64, index => {
                if (broker.Authorize(id, Fixture.Request(), r => {
                    Interlocked.Increment(ref prompts);
                    return r == request;
                })) Interlocked.Increment(ref granted);
            });
            long last = Stopwatch.GetTimestamp();
            Check(prompts == 1 && granted == 1, "one previewed prompt and grant");
            var leases = new SendLease[64];
            Parallel.For(0, leases.Length, i => leases[i] = broker.Consume(id, Fixture.Request()));
            Check(leases.Count(x => x != null) == 1 && policy.Creations == 1, "one send attempt");
            using (var lease = leases.Single(x => x != null))
            {
                Check(lease.Valid && lease.Binding == request.Binding && lease.Body.SequenceEqual(request.CopyBody()),
                      "exact bytes and binding");
                Check(lease.Deadline >= first + 300*Stopwatch.Frequency &&
                      lease.Deadline <= last + 300*Stopwatch.Frequency, "system clock deadline");
                lease.Complete = lease.MayHaveSent = true;
                Parallel.For(0, 64, i => {
                    if (broker.Accept(lease, Fixture.Request())) Interlocked.Increment(ref accepted);
                });
                Check(accepted == 1 && !broker.Accept(lease, request), "one completed reply");
            }
        }
    }

    static void Late()
    {
        var request = Fixture.Request();
        var policy = new PrivacyPolicy();
        using (var broker = new ApprovalBroker(policy))
        {
            var id = Fixture.Grant(broker, request);
            using (var partial = broker.Consume(id, request))
            {
                partial.MayHaveSent = true;
                Check(!broker.Accept(partial, request) && partial.Cancelled && partial.MayHaveSent,
                      "partial cannot become complete");
                partial.Complete = true;
                Check(!broker.Accept(partial, request), "late completion after failure");
            }
            id = Fixture.Grant(broker, request);
            using (var old = broker.Consume(id, request))
            {
                var next = Fixture.Grant(broker, request);
                Check(next != id && old.Cancelled, "replacement cancels earlier work");
                using (var lease = broker.Consume(next, request))
                {
                    old.Complete = lease.Complete = old.MayHaveSent = lease.MayHaveSent = true;
                    Check(!broker.Accept(old, request) && broker.Accept(lease, request),
                          "stale result cannot disturb current");
                }
            }
            id = Fixture.Grant(broker, request);
            using (var lease = broker.Consume(id, request))
            {
                lease.Complete = lease.MayHaveSent = true;
                policy.Generation += 2;
                Check(!broker.Accept(lease, request) && lease.Cancelled, "reopened protection");
            }
            id = Fixture.Grant(broker, request);
            using (var lease = broker.Consume(id, request))
            {
                lease.Complete = lease.MayHaveSent = true;
                broker.Dispose();
                Check(lease.Cancelled && !lease.Disposed && !broker.Accept(lease, request), "shutdown");
                Check(broker.Preview(request) == null, "shutdown is final");
            }
        }
    }

    // Hold a real call stack outside the broker, then demand cancellation before releasing it.
    static void CancelDuring(string phase)
    {
        var request = Fixture.Request();
        var policy = new PrivacyPolicy();
        using (var broker = new ApprovalBroker(policy))
        using (var entered = new ManualResetEventSlim())
        using (var resume = new ManualResetEventSlim())
        {
            Action pause = () => { entered.Set(); resume.Wait(5000); };
            Func<bool> action;
            if (phase == "preview")
            {
                policy.Inspect = pause;
                action = () => broker.Preview(request) != null;
            }
            else if (phase == "prompt")
            {
                var id = broker.Preview(request);
                action = () => broker.Authorize(id, request, r => { pause(); return true; });
            }
            else
            {
                var id = Fixture.Grant(broker, request);
                if (phase == "accept")
                {
                    var lease = broker.Consume(id, request);
                    lease.Complete = lease.MayHaveSent = true;
                    lease.Inspect = pause;
                    action = () => broker.Accept(lease, request);
                }
                else
                {
                    if (phase == "create") policy.Creating = pause;
                    else policy.Inspect = pause;
                    action = () => broker.Consume(id, request) != null;
                }
            }
            var blocked = Task.Factory.StartNew(action, TaskCreationOptions.LongRunning);
            try
            {
                Check(entered.Wait(2000), phase + " reached");
                var cancel = Task.Factory.StartNew(broker.Cancel, TaskCreationOptions.LongRunning);
                Check(cancel.Wait(500), phase + " did not block cancellation");
            }
            finally { resume.Set(); }
            Check(blocked.Wait(2000) && !blocked.Result, phase + " no stale publication");
            if (phase == "create") Check(policy.Last.Disposed, "unpublished lease cleaned up");
            if (phase == "accept") Check(policy.Last.Cancelled, "in-flight lease cancelled");
            if (phase == "verify") Check(policy.Creations == 0, "no lease after cancellation");
        }
    }

    // BUG-058. Freeze the first cancellation just before it signals the sender.
    // Neither replacing the slot nor reporting a second cancellation may get ahead of it.
    static void RevokeBeforeUnlink(string operation, bool close)
    {
        var request = Fixture.Request();
        var changed = Fixture.Request(configuration:18);
        using (var broker = new ApprovalBroker(new PrivacyPolicy()))
        using (var lease = broker.Consume(Fixture.Grant(broker, request), request))
        using (var cancelling = new ManualResetEventSlim())
        using (var competing = new ManualResetEventSlim())
        using (var resume = new ManualResetEventSlim())
        {
            string name = operation + (close ? " then dispose" : " then cancel");
            var slot = typeof(ApprovalBroker).GetField("active", BindingFlags.Instance|BindingFlags.NonPublic);
            var original = slot.GetValue(broker);
            lease.BeforeCancel = () => { cancelling.Set(); resume.Wait(5000); };
            var first = Task.Factory.StartNew(delegate {
                switch (operation)
                {
                    case "replace": broker.Preview(changed); break;
                    case "reject": broker.Accept(lease, changed); break;
                    case "incomplete": broker.Accept(lease, request); break;
                    case "cancel": broker.Cancel(); break;
                    case "dispose": broker.Dispose(); break;
                    default: throw new InvalidOperationException();
                }
            }, TaskCreationOptions.LongRunning);
            Task<bool> second;
            bool tracked, early;
            try
            {
                Check(cancelling.Wait(2000), name + " reached signal");
                tracked = original != null && Object.ReferenceEquals(slot.GetValue(broker), original);
                second = Task.Factory.StartNew(delegate {
                    competing.Set();
                    if (close) broker.Dispose(); else broker.Cancel();
                    return lease.Cancelled;
                }, TaskCreationOptions.LongRunning);
                Check(competing.Wait(2000), name + " contender started");
                early = second.Wait(50);
            }
            finally { resume.Set(); }
            Check(first.Wait(2000) && second.Wait(2000), name + " both finish");
            Check(tracked, name + " lease remained tracked until signalled");
            Check(!early && second.Result, name + " cancellation could not pass an unsignalled lease");
            Check(lease.Cancelled && !lease.Disposed && !broker.Accept(lease, request), name + " no late result");
        }
    }

    static void SignalFailure()
    {
        var request = Fixture.Request();
        using (var broker = new ApprovalBroker(new PrivacyPolicy()))
        using (var lease = broker.Consume(Fixture.Grant(broker, request), request))
        {
            lease.Complete = lease.MayHaveSent = true;
            lease.BeforeCancel = delegate { throw new System.IO.IOException(); };
            try
            {
                Check(broker.Preview(request) == null && !lease.Cancelled, "signal failure blocks replacement");
                Check(!broker.Accept(lease, request), "failed revocation rejects completed reply");
                bool failed = false;
                try { broker.Cancel(); } catch (System.IO.IOException) { failed = true; }
                Check(failed, "cancellation failure reported");
            }
            finally { lease.BeforeCancel = null; }
            broker.Cancel();
            Check(lease.Cancelled, "failed revocation kept old lease for another cancellation");
        }
    }

    static int Main()
    {
        return Fixture.Run(delegate {
            Denials();
            Binding();
            Concurrency();
            Late();
            foreach (var phase in new[] {"preview","prompt","verify","create","accept"}) CancelDuring(phase);
            foreach (var op in new[] {"replace","reject","incomplete","cancel","dispose"})
                foreach (bool close in new[] {false,true}) RevokeBeforeUnlink(op,close);
            SignalFailure();
        });
    }
}
