using System;
using System.IO;
using System.Text.RegularExpressions;

// For a seekable media request expose only the requested bytes. All offsets are Int64.
internal sealed class Clip : Stream
{
    readonly FileStream file;
    readonly long start,length;
    public Clip(string path, long offset, long count)
    {
        file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (offset < 0 || offset > file.Length || count < 1 || count > file.Length-offset)
        {
            file.Dispose();
            throw new ArgumentOutOfRangeException();
        }
        file.Position = start = offset;
        length = count;
    }

    public static bool Range(string header, long size, out long first, out long last)
    {
        first = 0; last = size-1;
        if (size<=0) return false;
        if (header == null) return true;
        var m = Regex.Match(header, @"\Abytes=([0-9]*)-([0-9]*)\z");
        if (!m.Success) return false;
        var a = m.Groups[1].Value;
        var b = m.Groups[2].Value;
        if (a.Length==0)
        {
            long n;
            if (!long.TryParse(b,out n) || n<=0) return false;
            first = Math.Max(0,size-n);
            return true;
        }
        if (!long.TryParse(a,out first) || first >= size) return false;
        if (b.Length>0 && !long.TryParse(b,out last)) return false;
        last = Math.Min(size-1,last);
        return first <= last;
    }

    public override long Position {
        get {return file.Position-start;}
        set {if (value<0 || value>length) throw new IOException(); file.Position = start+value;}
    }
    public override long Seek(long offset, SeekOrigin origin)
    {
        long basis;
        switch (origin)
        {
            case SeekOrigin.Begin: basis=0;break;
            case SeekOrigin.Current: basis=Position;break;
            case SeekOrigin.End: basis=Length;break;
            default: throw new ArgumentOutOfRangeException();
        }
        Position=checked(basis+offset);
        return Position;
    }
    public override int Read(byte[] b, int offset, int count)
    {
        return file.Read(b,offset,(int)Math.Min(length-Position,count));
    }
    public override long Length {get{return length;}}
    public override bool CanRead {get{return true;}}
    public override bool CanSeek {get{return true;}}
    public override bool CanWrite {get{return false;}}
    public override void Flush() {}
    public override void SetLength(long value) {throw new NotSupportedException();}
    public override void Write(byte[] b,int offset,int count) {throw new NotSupportedException();}
    protected override void Dispose(bool disposing)
    {
        if (disposing) file.Dispose();
        base.Dispose(disposing);
    }
}
