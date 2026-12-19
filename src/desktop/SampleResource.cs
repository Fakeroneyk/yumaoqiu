using System;
using System.IO;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;

// One already assembled WebView response. No browser or core I/O on Read.
// The validity predicate must only read the lease flag and monotonic deadlines.
internal sealed class SampleResource : Stream
{
    const int Block = 262144, Limit = 64 * 1024 * 1024;
    static readonly Regex Address = new Regex(@"\Ahttps://studio\.invalid/sample/[0-9a-f]{32}\.mp4\z");

    readonly object gate = new object();
    volatile bool revoked;
    byte[] content;
    Func<bool> valid;
    int position;

    SampleResource(byte[] content, Func<bool> valid)
    {
        this.content = content;
        this.valid = valid;
    }

    // Do not parse Range or disclose the resource size until this check passes.
    internal static bool Authorized(string method, string uri, string expectedUri,
                                    bool trusted, bool document, bool media)
    {
        return trusted && document && media && method == "GET" && uri != null &&
               uri == expectedUri && Address.IsMatch(uri);
    }

    // Called on the single pipe worker. fetch transfers ownership of a fresh
    // array for each exact block. Never publish a partially assembled response.
    internal static SampleResource Load(SampleRange range, Func<long, int, byte[]> fetch, Func<bool> valid)
    {
        if (range == null) throw new ArgumentNullException("range");
        if (fetch == null) throw new ArgumentNullException("fetch");
        if (valid == null) throw new ArgumentNullException("valid");
        if ((range.Status != 200 && range.Status != 206) || range.Length < 1 || range.Length > Limit ||
            range.First < 0 || range.Last < range.First || range.Last - range.First != range.Length - 1)
            throw new InvalidDataException();
        if (!valid()) throw new OperationCanceledException();
        var data = new byte[(int)range.Length];
        try
        {
            for (int offset = 0; offset < data.Length; )
            {
                int count = Math.Min(data.Length - offset, Block);
                if (!valid()) throw new OperationCanceledException();
                byte[] chunk = fetch(range.First + offset, count);
                try
                {
                    if (!valid()) throw new OperationCanceledException();
                    if (chunk == null || chunk.Length != count) throw new InvalidDataException();
                    Buffer.BlockCopy(chunk, 0, data, offset, count);
                }
                finally
                {
                    if (chunk != null) Array.Clear(chunk, 0, chunk.Length);
                }
                offset += count;
            }
            if (!valid()) throw new OperationCanceledException();
            return new SampleResource(data, valid);
        }
        catch
        {
            Array.Clear(data, 0, data.Length);
            throw;
        }
    }

    internal void Revoke()
    {
        // A concurrent copy must see the revocation before we wait for its lock.
        revoked = true;
        lock (gate)
        {
            if (content == null) return;
            Array.Clear(content, 0, content.Length);
            content = null;
            valid = null;
        }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) Revoke();
        base.Dispose(disposing);
    }

    void CheckLease()
    {
        // Called under gate. A failed deadline check is permanent.
        if (!revoked)
        {
            bool active = false;
            try { active = valid(); }
            finally { if (!active) Revoke(); }
        }
        if (revoked) throw new ObjectDisposedException("SampleResource");
    }

    public override bool CanRead { get { return !revoked; } }
    public override bool CanSeek { get { return !revoked; } }
    public override bool CanWrite { get { return false; } }
    public override long Length { get { lock (gate) { CheckLease(); return content.Length; } } }

    public override long Position
    {
        get { lock (gate) { CheckLease(); return position; } }
        set
        {
            lock (gate)
            {
                CheckLease();
                if (value < 0 || value > content.Length) throw new ArgumentOutOfRangeException("value");
                position = (int)value;
            }
        }
    }

    public override long Seek(long offset, SeekOrigin origin)
    {
        lock (gate)
        {
            CheckLease();
            int start;
            switch (origin)
            {
                case SeekOrigin.Begin: start = 0; break;
                case SeekOrigin.Current: start = position; break;
                case SeekOrigin.End: start = content.Length; break;
                default: throw new ArgumentException("origin");
            }
            if (offset < -start || offset > content.Length - start) throw new IOException();
            position = start + (int)offset;
            return position;
        }
    }

    public override int Read(byte[] buffer, int offset, int count)
    {
        return ReadCore(buffer, offset, count, CancellationToken.None);
    }

    int ReadCore(byte[] buffer, int offset, int count, CancellationToken cancel)
    {
        if (buffer == null) throw new ArgumentNullException("buffer");
        if (offset < 0) throw new ArgumentOutOfRangeException("offset");
        if (count < 0) throw new ArgumentOutOfRangeException("count");
        if (offset > buffer.Length - count) throw new ArgumentException();
        lock (gate)
        {
            cancel.ThrowIfCancellationRequested();
            CheckLease();
            int copied = Math.Min(count, content.Length - position);
            if (copied == 0) return 0;
            Buffer.BlockCopy(content, position, buffer, offset, copied);
            try
            {
                CheckLease();
                cancel.ThrowIfCancellationRequested();
            }
            catch
            {
                Array.Clear(buffer, offset, copied);
                throw;
            }
            position += copied;
            return copied;
        }
    }

    public override Task<int> ReadAsync(byte[] buffer, int offset, int count, CancellationToken cancel)
    {
        var result = new TaskCompletionSource<int>();
        try { result.SetResult(ReadCore(buffer, offset, count, cancel)); }
        catch (OperationCanceledException) { result.SetCanceled(); }
        catch (Exception error) { result.SetException(error); }
        return result.Task;
    }

    public override void Flush() { }
    public override void SetLength(long value) { throw new NotSupportedException(); }
    public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
}
