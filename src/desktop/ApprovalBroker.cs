using System;
using System.Threading.Tasks;
using System.Windows.Forms;

// One per trusted host session. Changing the current facts, service or credentials
// must call Cancel before publishing the new context, even if it later changes back.
internal sealed class ApprovalBroker : IDisposable
{
    enum Phase { Preparing, Previewed, Confirming, Approved, Issuing, InFlight, Receiving, Revoking }

    sealed class Ticket
    {
        internal readonly string Id = Guid.NewGuid().ToString("N");
        internal readonly CoachRequest Request;
        internal readonly string Binding;
        internal Phase Stage;
        internal long Generation, Confirmed, Deadline;
        internal SendLease Lease;

        internal Ticket(CoachRequest request)
        {
            Request = request;
            Stage = Phase.Preparing;
            Binding = request == null ? null : request.Binding;
        }

        internal bool Matches(CoachRequest current)
        {
            return current != null && current.Binding == Binding && Request.Binding == Binding &&
                   Request.VerifyBinding() && (Request == current || current.VerifyBinding());
        }

        internal bool Live()
        {
            long now = ApprovalTime.Now;
            return now >= Confirmed && now < Deadline;
        }
    }

    readonly PrivacyPolicy policy;
    readonly object gate = new object();
    Ticket active;
    bool closed;

    internal ApprovalBroker(PrivacyPolicy policy)
    {
        if (policy == null) throw new ArgumentNullException("policy");
        this.policy = policy;
    }

    // Called with gate held. Cancel signals the dedicated event with a bounded
    // policy wait and no lease lock, disk I/O or worker wait. If signalling
    // fails, retain the old lease for cancellation and veto any pending reply.
    void ReplaceUnderGate(Ticket next)
    {
        if (active != null && active.Lease != null)
        {
            active.Stage = Phase.Revoking;
            active.Lease.Cancel();
        }
        active = next;
    }

    // Keep dialogs, policy reads, hashes and transport work outside the gate.
    Ticket Claim(string id, Phase from, Phase to)
    {
        lock (gate)
        {
            if (active == null || active.Stage != from) return null;
            if (active.Id != id)
            {
                ReplaceUnderGate(null);
                return null;
            }
            active.Stage = to;
            return active;
        }
    }

    bool Current(Ticket ticket)
    {
        lock (gate) return active == ticket;
    }

    void Forget(Ticket ticket)
    {
        lock (gate) if (active == ticket) ReplaceUnderGate(null);
    }

    bool Verify(Ticket ticket, CoachRequest current)
    {
        return ticket.Matches(current) &&
               policy.RelaxedGeneration(ticket.Request.ArchiveId) == ticket.Generation &&
               Current(ticket);
    }

    internal string Preview(CoachRequest request)
    {
        var ticket = new Ticket(request);
        try
        {
            lock (gate)
            {
                if (closed) return null;
                ReplaceUnderGate(ticket);
            }
            if (request != null && ticket.Matches(request))
            {
                ticket.Generation = policy.RelaxedGeneration(request.ArchiveId);
                lock (gate)
                {
                    if (active == ticket && ticket.Generation > 0)
                    {
                        ticket.Stage = Phase.Previewed;
                        return ticket.Id;
                    }
                }
            }
        }
        catch (Exception) { /* An unavailable policy or damaged request cannot authorize. */ }
        Forget(ticket);
        return null;
    }

    // Only trusted, in-process code can supply a confirmation function. The page
    // cannot provide a decision, a timestamp, a request or a sender capability.
    internal bool Authorize(string id, CoachRequest current, Func<CoachRequest, bool> confirm)
    {
        var ticket = Claim(id, Phase.Previewed, Phase.Confirming);
        if (ticket == null) return false;
        try
        {
            if (confirm != null && Verify(ticket, current) && confirm(ticket.Request) &&
                AfterConfirmation(ticket, current, ApprovalTime.Now)) return Approve(ticket);
        }
        catch (Exception) { /* A failed confirmation cannot be replayed. */ }
        Forget(ticket);
        return false;
    }

    // Await from the host UI. Claim before queueing so cancellation and a
    // replacement preview can never transfer to an old queued operation.
    internal async Task<bool> AuthorizeNativeAsync(string id, CoachRequest current, Form owner)
    {
        var ticket = Claim(id, Phase.Previewed, Phase.Confirming);
        if (ticket == null) return false;
        try
        {
            if (ApprovalConfirmation.Available(owner) &&
                await Task.Run(() => Verify(ticket, current)))
            {
                long clicked = ApprovalConfirmation.Ask(owner, ticket.Request, () => Current(ticket));
                if (clicked >= 0 && await Task.Run(() => AfterConfirmation(ticket, current, clicked)) &&
                    ApprovalConfirmation.Available(owner)) return Approve(ticket);
            }
        }
        catch (Exception) { /* Includes a closed dialog or a failed monotonic deadline. */ }
        Forget(ticket);
        return false;
    }

    bool AfterConfirmation(Ticket ticket, CoachRequest current, long timestamp)
    {
        if (timestamp < 0) return false;
        ticket.Confirmed = timestamp;
        ticket.Deadline = checked(timestamp + 300L * ApprovalTime.Frequency);
        return Verify(ticket, current);
    }

    bool Approve(Ticket ticket)
    {
        lock (gate)
        {
            if (active != ticket) return false;
            if (!ticket.Live()) { ReplaceUnderGate(null); return false; }
            ticket.Stage = Phase.Approved;
            return true;
        }
    }

    internal SendLease Consume(string id, CoachRequest current)
    {
        // Claim before recomputing. Failed or interrupted creation is never replayable.
        var ticket = Claim(id, Phase.Approved, Phase.Issuing);
        if (ticket == null) return null;
        SendLease lease = null;
        try
        {
            if (ticket.Live() && Verify(ticket, current) && ticket.Live())
            {
                var body = ticket.Request.CopyBody();
                lease = SendLease.Create(policy, ticket.Request.ArchiveId, ticket.Generation,
                                         ticket.Deadline, body, ticket.Binding);
                if (lease != null && lease.Valid)
                {
                    lock (gate)
                    {
                        if (active == ticket && ticket.Live())
                        {
                            ticket.Lease = lease;
                            ticket.Stage = Phase.InFlight;
                            return lease;
                        }
                    }
                }
            }
        }
        catch (Exception) { /* No published capability. */ }
        Forget(ticket);
        if (lease != null) lease.Dispose();
        return null;
    }

    internal bool Accept(SendLease lease, CoachRequest current)
    {
        Ticket ticket;
        lock (gate)
        {
            if (active == null || active.Stage != Phase.InFlight || active.Lease != lease)
                return false; // A late reply cannot invalidate the next request.
            ticket = active;
            ticket.Stage = Phase.Receiving;
        }
        try
        {
            // TryAccept consumes the completed reply under the sender's policy
            // mutex. A concurrent host cancellation can still veto publication.
            if (ticket.Live() && Verify(ticket, current) && lease.Valid && lease.Complete &&
                ticket.Live() && lease.TryAccept())
            {
                lock (gate)
                {
                    if (active == ticket && ticket.Stage == Phase.Receiving && ticket.Live())
                    {
                        // Only a fully accepted, exited sender can be dropped without cancellation.
                        active = null;
                        return true;
                    }
                }
            }
        }
        catch (Exception) { /* Any failure burns this result, including transport loss. */ }
        Forget(ticket);
        return false;
    }

    void Revoke(bool close)
    {
        lock (gate)
        {
            if (close) closed = true;
            // A published lease still belongs to the caller for MayHaveSent and disposal.
            ReplaceUnderGate(null);
        }
    }

    internal void Cancel() { Revoke(false); }
    public void Dispose() { Revoke(true); }
}
