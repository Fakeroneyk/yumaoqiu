using System;

internal sealed partial class CoreClient
{
    // The controller schedules calls off the UI thread. Share the existing
    // single-flight pipe so import and sample replies cannot interleave.
    internal SampleReply Sample(SampleRequest request)
    {
        if (request == null) throw new ArgumentNullException("request");
        return Exchange(request.Bytes, request.Read);
    }
}
