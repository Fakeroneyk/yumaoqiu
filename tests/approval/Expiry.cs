using System;

internal static class Expiry
{
    static void Check(bool ok, string name) { Fixture.Check(ok, name); }

    static void Tests()
    {
        var request = Fixture.Request();
        var policy = new PrivacyPolicy();
        using (var broker = new ApprovalBroker(policy))
        {
            var id = broker.Preview(request);
            ApprovalTime.Now += 400000;
            long confirmed = 0;
            Check(broker.Authorize(id, request, delegate {
                confirmed = ApprovalTime.Now += 2000;
                policy.Inspect = () => { policy.Inspect = null; ApprovalTime.Now += 100; };
                return true;
            }), "start at explicit confirmation");
            ApprovalTime.Now = confirmed + 299999;
            using (var lease = broker.Consume(id, request))
            {
                Check(lease != null && lease.Deadline == confirmed + 300000, "299999 ms");
                lease.Complete = lease.MayHaveSent = true;
                ApprovalTime.Now++;
                Check(!broker.Accept(lease, request) && lease.Cancelled, "late reply at 300000 ms");
            }

            id = Fixture.Grant(broker, request);
            ApprovalTime.Now += 300000;
            int before = policy.Creations;
            Check(broker.Consume(id, request) == null && before == policy.Creations, "expired before claim");
            ApprovalTime.Now--;
            Check(broker.Consume(id, request) == null, "expired grant burned");

            id = Fixture.Grant(broker, request);
            ApprovalTime.Now--;
            Check(broker.Consume(id, request) == null, "negative elapsed time");

            id = Fixture.Grant(broker, request);
            policy.Inspect = () => { policy.Inspect = null; ApprovalTime.Now += 300000; };
            Check(broker.Consume(id, request) == null && policy.Creations == before, "expired rechecking policy");

            id = Fixture.Grant(broker, request);
            policy.Creating = () => { ApprovalTime.Now += 300000; };
            Check(broker.Consume(id, request) == null && policy.Last.Disposed, "expired creating lease");
            policy.Creating = null;

            id = broker.Preview(request);
            Check(!broker.Authorize(id, request, delegate {
                policy.Inspect = () => { policy.Inspect = null; ApprovalTime.Now += 300000; };
                return true;
            }), "expired rechecking confirmation");
            Check(broker.Consume(id, request) == null, "no refresh on failed approval");

            id = broker.Preview(request);
            ApprovalTime.Now = Int64.MaxValue - 1;
            Check(!broker.Authorize(id, request, Fixture.Yes), "overflow");
        }
    }

    static int Main() { return Fixture.Run(Tests); }
}
