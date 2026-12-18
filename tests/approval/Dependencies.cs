// Compiled only by tests/approval/check.py. No archive, transport worker or network.
using System;
using System.Threading;

internal sealed class PrivacyPolicy
{
    internal long Generation = 4;
    internal Action Inspect = null, Creating = null;
    internal int Creations;
    internal SendLease Last;

    internal long RelaxedGeneration(string archive)
    {
        Action inspect = Inspect;
        if (inspect != null) inspect();
        return archive == new string('a', 32) ? Generation : -1;
    }
}

internal sealed class SendLease : IDisposable
{
    readonly PrivacyPolicy owner;
    readonly long generation;
    internal readonly long Deadline;
    internal readonly byte[] Body;
    internal readonly string Binding;
    internal bool Complete = false, MayHaveSent = false;
    internal volatile bool Cancelled, Disposed;
    internal Action Inspect = null, BeforeCancel = null;
    int accepted;

    SendLease(PrivacyPolicy policy, long at, long deadline, byte[] bytes, string binding)
    {
        owner = policy;
        generation = at;
        Deadline = deadline;
        Body = bytes;
        Binding = binding;
    }

    internal static SendLease Create(PrivacyPolicy policy, string archive, long generation,
                                     long deadline, byte[] body, string binding)
    {
        Interlocked.Increment(ref policy.Creations);
        var lease = new SendLease(policy, generation, deadline, body, binding);
        policy.Last = lease;
        if (policy.Creating != null) policy.Creating();
        return lease;
    }

    internal bool Valid
    {
        get
        {
            if (Inspect != null) Inspect();
            // Time checks belong to the broker tests. Never hide a missed check in the fixture.
            return owner.Generation == generation && !Cancelled && !Disposed && accepted == 0;
        }
    }

    internal bool TryAccept()
    {
        return Valid && Complete && Interlocked.Exchange(ref accepted, 1) == 0;
    }

    internal void Cancel()
    {
        if (Cancelled) return;
        if (BeforeCancel != null) BeforeCancel();
        Cancelled = true;
    }
    public void Dispose() { Cancel(); Disposed = true; }
}

internal static class Fixture
{
    internal const string Target = "https://coach.invalid/v1/chat/completions";
    internal const string Model = "local-evaluation-1";
    internal static CoachRequest Request(string endpoint = Target, string model = Model,
        long configuration = 17, long credential = 2, char archive = 'a', char snapshot = 'b')
    {
        return CoachRequest.Probe(new string(archive,32), new string(snapshot,64),
                                  configuration, credential, endpoint, model, false, false);
    }

    internal static bool Yes(CoachRequest request) { return true; }

    internal static string Grant(ApprovalBroker broker, CoachRequest request)
    {
        var id = broker.Preview(request);
        Check(!String.IsNullOrEmpty(id) && broker.Authorize(id, request, Yes), "grant");
        return id;
    }

    static int checks;
    internal static void Check(bool test, string name)
    {
        if (!test) throw new Exception("Failed at " + name + " after " + checks + " checks.");
        Interlocked.Increment(ref checks);
    }

    internal static int Run(Action tests)
    {
        try
        {
            tests();
            return Finish();
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.GetType().Name + " " + ex.Message);
            return 1;
        }
    }

    internal static int Finish()
    {
        Console.WriteLine("OK " + checks);
        return 0;
    }
}
