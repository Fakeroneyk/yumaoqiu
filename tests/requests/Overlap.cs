using System;
using System.Reflection;
using System.Threading;
using System.Threading.Tasks;

// BUG-058. The worker is parked at its last adapter read. Exercise the
// same lease's preflight and final write guard independently, so the
// check still covers a pause after preflight without a production hook.
internal static partial class Flow
{
    static object PrivateField(object obj, string key)
    {
        return obj.GetType().GetField(key,BindingFlags.Instance | BindingFlags.NonPublic).GetValue(obj);
    }

    static void ConcurrentDispose(PrivacyPolicy policy, int prefix)
    {
        stageName = "dispose-race-" + prefix;
        using (var broker = new ApprovalBroker(policy))
        using (var lease = Begin(broker))
        using (var sink = new MemorySink())
        using (var ready = new CountdownEvent(10))
        using (var start = new ManualResetEventSlim())
        {
            sink.HoldBinding(prefix);
            Check(sink.Start(lease,Request.Binding));
            Await(() => sink.Arrived);
            var group = new Task[10];
            for (int i = 0; i < group.Length; ++i)
            {
                int role = i;
                group[i] = Task.Factory.StartNew(delegate {
                    ready.Signal();
                    if (!start.Wait(3000)) throw new TimeoutException();
                    if (role == 0) lease.Dispose();
                    else if (role == 1) broker.Cancel();
                    else for (int n = 0; n < 32; ++n) lease.Cancel();
                },TaskCreationOptions.LongRunning);
            }
            Check(ready.Wait(2000));
            start.Set();
            Check(Task.WaitAll(group,2000));
            sink.Release();
            Await(() => sink.Done);
            Check(sink.Count == prefix && lease.MayHaveSent == (prefix != 0));
            Check(!lease.Valid && !broker.Accept(lease,Request));
            Check(policy.RelaxedGeneration(Archive) > 0);
            Console.WriteLine(stageName + " received=" + sink.Count);
        }
    }

    static void Overlap(PrivacyPolicy policy, int prefix, string action)
    {
        stageName = "overlap-" + action + "-" + prefix;
        using (var broker = new ApprovalBroker(policy))
        using (var lease = Begin(broker))
        using (var sink = new MemorySink())
        {
            sink.HoldBinding(prefix);
            Check(sink.Start(lease,Request.Binding));
            Await(() => sink.Arrived);
            Check(sink.Count == prefix);
            var boundary = (SendBoundary)PrivateField(lease,"scope");
            Check(boundary.Preflight() == SendOutcome.Pending);
            object previous = PrivateField(broker,"active");
            Task first;
            int observed;
            bool stopped;
            lock (PrivateField(lease,"sync"))
            {
                first = Task.Factory.StartNew(delegate {
                    if (action.StartsWith("swap",StringComparison.Ordinal)) broker.Preview(Changed);
                    else if (action == "revoke") broker.Cancel();
                    else if (action == "close") broker.Dispose();
                    else if (action == "reject" && broker.Accept(lease,Changed)) throw new Exception();
                },TaskCreationOptions.LongRunning);
                Await(() => !ReferenceEquals(previous,PrivateField(broker,"active")));
                Task second = Task.Factory.StartNew(delegate {
                    if (action == "swap-exit") broker.Dispose();
                    else broker.Cancel();
                },TaskCreationOptions.LongRunning);
                Check(second.Wait(1000));
                int attempts = 0;
                var result = boundary.Guard(delegate {
                    attempts++;
                    return SendOutcome.Pending;
                });
                Check(result == SendOutcome.Cancelled && attempts == 0);
                sink.Release();
                Await(() => sink.Done || sink.Count != prefix);
                observed = sink.Count;
                stopped = first.Wait(200);
            }
            Check(first.Wait(3000));
            Await(() => lease.Finished);
            Console.WriteLine(stageName + " received=" + observed);
            Check(observed == prefix && sink.Count == prefix && stopped);
            Check(lease.MayHaveSent == (prefix != 0) && !broker.Accept(lease,Request));
        }
    }
}
