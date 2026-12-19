using System;

internal sealed partial class CoreClient
{
    // The controller schedules calls off the UI thread. Share the existing
    // single-flight pipe so import and sample replies cannot interleave.
    internal SampleReply Sample(SampleRequest request)
    {
        if (request == null) throw new ArgumentNullException("request");
        SampleReply pending = null;
        try
        {
            // Exchange rechecks the core after parsing the reply. Until it
            // returns, no caller can revoke the decoded block on failure.
            return Exchange(request.Bytes, stream => pending = request.Read(stream));
        }
        catch
        {
            if (pending != null && pending.Data != null)
                Array.Clear(pending.Data, 0, pending.Data.Length);
            throw;
        }
    }
}
