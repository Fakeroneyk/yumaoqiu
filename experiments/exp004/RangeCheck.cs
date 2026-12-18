using System;
using System.IO;

static class RangeCheck
{
    static void Check(bool ok)
    {
        if(!ok)throw new Exception("Range contract failed");
    }

    static void Main()
    {
        long a,b;
        const long size=5000000001L;
        Check(Clip.Range(null,size,out a,out b)&&a==0&&b==size-1);
        Check(Clip.Range("bytes=4294967296-",size,out a,out b)&&a==4294967296L&&b==size-1);
        Check(Clip.Range("bytes=-11",size,out a,out b)&&a==size-11&&b==size-1);
        Check(Clip.Range("bytes=5000000000-6000000000",size,out a,out b)&&a==b&&a==size-1);
        foreach(string bad in new[] {"bytes=5000000001-","bytes=3-2","bytes=1-2,4-5",
            "bytes=-0","bytes=-","bytes=9223372036854775808-","bytes= 0-"})
            Check(!Clip.Range(bad,size,out a,out b));
        // Native local-only test. The video path and file contents never enter the WebView.
        var raw = Directory.GetFiles(Path.Combine("..","..","..","实验视频"),"*.mp4");
        Array.Sort(raw,StringComparer.Ordinal);
        int passed=0;
        foreach (string path in raw)
        {
            long end=new FileInfo(path).Length;
            if (end<int.MaxValue+101L) continue;
            using(var slice=new Clip(path,end-100,53))
            using(var full=File.OpenRead(path))
            {
                byte[] buf=new byte[64];
                full.Position=end-100;
                Check(slice.Read(buf,0,64)==53 && slice.Read(buf,53,1)==0);
                for(int i=0;i<53;i++) Check(full.ReadByte()==buf[i]);
                Check(slice.Seek(-2,SeekOrigin.End)==51&&slice.ReadByte()==buf[51]);
                bool bounded=false;
                try{slice.Seek(-1,SeekOrigin.Begin);}catch(IOException){bounded=true;}
                Check(bounded);
                passed++;
            }
        }
        File.WriteAllText("ranges.txt",passed.ToString());
    }
}
