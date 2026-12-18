// Replaces the whole production clock file only in the isolated Expiry test executable.
internal static class ApprovalTime
{
    internal static long Now = 1000;
    internal const long Frequency = 1000;
}
