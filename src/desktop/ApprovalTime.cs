using System.Diagnostics;

// Same monotonic units as the isolated sender. Production has no alternate time source.
internal static class ApprovalTime
{
    internal static long Now { get { return Stopwatch.GetTimestamp(); } }
    internal static long Frequency { get { return Stopwatch.Frequency; } }
}
