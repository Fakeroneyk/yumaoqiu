using System;
using System.Linq;
using System.Security.Cryptography;
using System.Threading;

internal enum SendStage { Resolve, Connect, Handshake, Writable, Reply }

// No implementation is linked into the application in M0. An adapter must
// have an immutable verified target and perform only nonblocking operations.
// Advance returns false when more time is needed. Write returns the count
// accepted immediately, zero for would-block, and throws on disconnection.
internal interface ISendChannel
{
    string Binding { get; }
    bool Advance(SendStage stage);
    int Write(byte[] chunk);
}

internal static class SendTransfer
{
    static int started;

    static SendOutcome Advance(SendBoundary scope, ISendChannel channel, SendStage stage)
    {
        for (;;)
        {
            if (channel.Binding != scope.Binding) return SendOutcome.Revoked;
            bool connect = stage == SendStage.Resolve || stage == SendStage.Connect;
            SendOutcome status = connect ? scope.Preflight() : scope.Guard(null);
            if (status != SendOutcome.Pending) return status;
            // Polling must never own the mutex needed to revoke permission.
            if (channel.Advance(stage)) return scope.Guard(null);
            scope.Pause();
        }
    }

    static SendOutcome Execute(SendBoundary scope, ISendChannel channel)
    {
        using (var sha = SHA256.Create())
            if (!sha.ComputeHash(scope.Body).SequenceEqual(scope.Digest)) return SendOutcome.Failed;
        foreach (SendStage step in new[] { SendStage.Resolve, SendStage.Connect, SendStage.Handshake })
        {
            SendOutcome stage = Advance(scope, channel, step);
            if (stage != SendOutcome.Pending) return stage;
        }
        int offset = 0;
        while (offset < scope.Body.Length)
        {
            SendOutcome writable = Advance(scope, channel, SendStage.Writable);
            if (writable != SendOutcome.Pending) return writable;
            byte[] chunk = new byte[Math.Min(512, scope.Body.Length - offset)];
            Buffer.BlockCopy(scope.Body, offset, chunk, 0, chunk.Length);
            // The adapter's last potentially waiting action precedes the
            // host's file check. Only the short policy guard and Write follow.
            if (channel.Binding != scope.Binding) return SendOutcome.Revoked;
            SendOutcome checkedDisk = scope.Preflight();
            if (checkedDisk != SendOutcome.Pending) return checkedDisk;
            int sent = 0;
            SendOutcome status = scope.Guard(delegate
            {
                // If a channel throws or dies mid-call, never claim that the
                // remote side received nothing. Only a clean zero is definitive.
                scope.Progress.Write(SendBoundary.Possible, 1);
                sent = channel.Write(chunk);
                if (sent < 0 || sent > chunk.Length) return SendOutcome.Failed;
                if (sent == 0 && offset == 0) scope.Progress.Write(SendBoundary.Possible, 0);
                return SendOutcome.Pending;
            });
            if (status != SendOutcome.Pending) return status;
            if (sent == 0) scope.Pause();
            offset += sent;
        }
        SendOutcome response = Advance(scope, channel, SendStage.Reply);
        if (response != SendOutcome.Pending) return response;
        if (channel.Binding != scope.Binding) return SendOutcome.Revoked;
        return scope.Guard(delegate { return SendOutcome.Completed; });
    }

    // Only reachable in the dedicated single-transfer worker, after a valid
    // handoff. A non-cooperative adapter cannot keep a cancelled child alive.
    static SendOutcome RunWorker(SendBoundary scope, ISendChannel channel)
    {
        SendOutcome outcome = SendOutcome.Failed;
        var worker = new Thread(delegate()
        {
            try { outcome = Execute(scope, channel); }
            catch (Exception) { outcome = SendOutcome.Failed; }
        }) { IsBackground = true };
        worker.Start();
        while (!worker.Join(10))
        {
            SendOutcome state = scope.Guard(null);
            if (state == SendOutcome.Pending) continue;
            if (!worker.Join(750)) Environment.Exit(4);
            return state;
        }
        return outcome;
    }

    internal static bool Run(ISendChannel channel)
    {
        if (Interlocked.Exchange(ref started, 1) != 0 || channel == null) return false;
        using (var scope = new SendBoundary())
        {
            bool claimed = false;
            SendOutcome outcome = SendOutcome.Failed;
            try
            {
                scope.Receive();
                outcome = scope.Guard(delegate
                {
                    if (scope.Progress.Read(SendBoundary.Claimed) != 0) return SendOutcome.Failed;
                    scope.Progress.Write(SendBoundary.Claimed, 1);
                    claimed = true;
                    return SendOutcome.Pending;
                });
                if (claimed) outcome = RunWorker(scope, channel);
                return outcome == SendOutcome.Completed;
            }
            catch (Exception) { outcome = SendOutcome.Failed; return false; }
            finally
            {
                if (claimed) scope.Progress.Write(SendBoundary.Outcome, (int)outcome);
            }
        }
    }
}
