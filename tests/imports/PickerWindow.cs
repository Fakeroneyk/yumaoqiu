using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

// Only synthetic inputs. The test process starts on a private, non-input desktop.
// Never switch desktops or send simulated input to a foreground/global target.
static class PickerWindow
{
    const string User="user32.dll", Adv="advapi32.dll";
    static readonly IntPtr Zero = IntPtr.Zero;
    [DllImport(Adv, CharSet=CharSet.Unicode)] static extern int RegLoadAppKey(string path, out IntPtr h, int access, int flags, int reserved);
    [DllImport(Adv)] static extern int RegOverridePredefKey(IntPtr key, IntPtr tmp);
    [DllImport(Adv)] static extern int RegCloseKey(IntPtr key);
    [DllImport("kernel32")] static extern uint GetCurrentThreadId();
    [DllImport("kernel32")] static extern uint GetCurrentProcessId();
    [DllImport(User)] static extern IntPtr GetThreadDesktop(uint tid);
    [DllImport(User, CharSet=CharSet.Unicode)] static extern bool GetUserObjectInformation(IntPtr h, int cls, StringBuilder str, int size, out int actual);
    [DllImport(User)] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport(User)] static extern IntPtr GetWindow(IntPtr h, int rel);
    [DllImport(User, CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr h, int msg, IntPtr w, IntPtr l);

    static readonly Stopwatch watch=Stopwatch.StartNew();
    static readonly string initial=Environment.CurrentDirectory;
    static readonly string state=Path.Combine(initial,"trace.txt");
    static uint tid;
    static IntPtr owner;
    static Type picker;
    static string desktop,mode,target,folder,basename,other;
    static int step;
    static bool submitted;
    static void Log(string data) { File.AppendAllText(state,data+"\n",Encoding.ASCII); }
    static void Ensure(bool good,string stage)
    {
        if (!good) { Log("reject="+stage); Environment.Exit(4); }
    }

    static void CheckThread()
    {
        var name=new StringBuilder(160);
        int actual;
        Ensure(GetCurrentThreadId()==tid && GetUserObjectInformation(GetThreadDesktop(tid),2,name,name.Capacity*2,out actual)
               && name.ToString()==desktop && desktop.StartsWith("RallyLensTest-",StringComparison.Ordinal),"desktop");
    }

    static bool Own(IntPtr window)
    {
        uint pid;
        return window!=Zero && GetWindowThreadProcessId(window,out pid)==tid && pid==GetCurrentProcessId();
    }

    static T Child<T>(Form modal,string name) where T:Control
    {
        Control[] items=modal.Controls.Find(name,true);
        Ensure(items.Length==1 && items[0] is T && items[0].IsHandleCreated && items[0].FindForm()==modal
               && Own(items[0].Handle) && items[0].Visible,name);
        return (T)items[0];
    }

    static void Key(Control field,Keys key)
    {
        CheckThread();
        Ensure(Own(field.Handle) && field.Focus(),"focus");
        Ensure(PostMessage(field.Handle,0x100,(IntPtr)key,new IntPtr(1)),"post");
    }

    static void SelectItem(ListView list,string name)
    {
        ListViewItem hit=null;
        foreach (ListViewItem item in list.Items)
            if (item.Text==name)
            {
                Ensure(hit==null,"duplicate-row");
                hit=item;
            }
        Ensure(hit!=null,"entry");
        hit.Focused=hit.Selected=true;
        Ensure(list.SelectedItems.Count==1 && list.SelectedItems[0]==hit,"selected");
    }

    static void Tick(object sender,EventArgs args)
    {
        CheckThread();
        if (watch.ElapsedMilliseconds>9000) { Log("timeout="+step); Environment.Exit(8); }
        if (submitted) return;
        Form modal=null;
        foreach (Form f in Application.OpenForms)
            if (f.GetType()==picker && f.Visible && f.IsHandleCreated)
            {
                Ensure(modal==null,"duplicate-form");
                modal=f;
            }
        if (modal==null) return;
        Ensure(Own(owner) && Own(modal.Handle) && GetWindow(modal.Handle,4)==owner && modal.Modal,"owner");
        var box=Child<TextBox>(modal,"pathBox");
        var go=Child<Button>(modal,"go");
        var cancel=Child<Button>(modal,"cancel");
        var up=Child<Button>(modal,"up");
        var open=Child<Button>(modal,"open");
        var items=Child<ListView>(modal,"entries");
        var notice=Child<Label>(modal,"notice");
        Ensure(cancel.Enabled && box.AutoCompleteMode==AutoCompleteMode.None,"controls");
        if (!go.Enabled || !box.Enabled) return;
        if (step!=2 || mode!="retry") Ensure(items.Enabled,"navigation");
        Log("step="+step);
        if (step==0)
        {
            Ensure(box.Text=="" && !up.Enabled,"roots");
            foreach (ListViewItem row in items.Items)
                Ensure(row.Text.Length==3 && row.Text.Substring(1)==@":\","root");
            Ensure(items.Items.Count>0,"drive");
            if (mode=="esc") { submitted=true; Key(items,Keys.Escape); return; }
            if (mode=="cancel") { submitted=true; cancel.PerformClick(); return; }
            if (mode=="enter") { submitted=true; box.Text=target; Key(box,Keys.Enter); return; }
            if (Char.IsDigit(mode[0])) { submitted=true; box.Text=target; go.PerformClick(); return; }
            step++;
            box.Text=folder;
            go.PerformClick();
            if (mode=="cancel-load")
            {
                Ensure(!go.Enabled,"awaiting");
                submitted=true;
                cancel.PerformClick();
            }
            return;
        }
        if (step==1)
        {
            Ensure(box.Text==folder && up.Enabled && items.Items.Count==3,"rows");
            Ensure(items.Items[0].Text=="第一场" && items.Items[0].SubItems[1].Text=="文件夹","folder");
            if (mode=="list" || mode=="keys")
            {
                SelectItem(items,"第一场");
                step++;
                if (mode=="list") open.PerformClick();
                else Key(items,Keys.Enter);
                return;
            }
            SelectItem(items,other);
            Ensure(open.Enabled,"can-open");
            if (mode=="edited")
            {
                box.Text=target;
                Ensure(!items.Enabled && !open.Enabled,"stale-after-edit");
                // Selecting stale data programmatically must not reenable commands.
                SelectItem(items,basename);
                SelectItem(items,other);
                Ensure(!open.Enabled,"stale-reactivated");
                submitted=true;
                go.PerformClick();
                return;
            }
            Ensure(mode=="retry","scenario");
            step++;
            box.Text=folder+@"\不存在.mp4";
            go.PerformClick();
            return;
        }
        if (mode=="retry")
        {
            Ensure(step==2 && notice.Text.Length>0 && !notice.Text.Contains(initial) &&
                   box.Text==folder+@"\不存在.mp4" && box.Focused,"retry-hint");
            SelectItem(items,basename);
            SelectItem(items,other);
            Ensure(!items.Enabled && !open.Enabled,"stale-after-error");
            submitted=true;
            box.Text=target;
            go.PerformClick();
            return;
        }
        if (step==2)
        {
            Ensure(box.Text==folder+@"\第一场" && items.Items.Count==0 && up.Enabled && !open.Enabled,"child");
            step++;
            if (mode=="list") up.PerformClick();
            else Key(items,Keys.Back);
            return;
        }
        Ensure(step==3 && box.Text==folder && up.Enabled,"back");
        SelectItem(items,basename);
        Ensure(open.Enabled,"opened");
        submitted=true;
        if (mode=="list") open.PerformClick();
        else Key(items,Keys.Enter);
    }

    static int Test(string package)
    {
        CheckThread();
        picker=Assembly.LoadFrom(package).GetType("NativePicker",true);
        var choose=picker.GetMethod("Choose",BindingFlags.Static|BindingFlags.NonPublic);
        Ensure(choose!=null && picker.IsSubclassOf(typeof(Form)),"entry");
        using (var form=new Form { ShowInTaskbar=false, Opacity=0 })
        using (var timer=new Timer { Interval=110 })
        {
            owner=form.Handle;
            Ensure(Own(owner),"owner");
            timer.Tick+=Tick;
            timer.Start();
            string selected=(string)choose.Invoke(null,new object[]{form});
            timer.Stop();
            CheckThread();
            Log("return_ms="+watch.ElapsedMilliseconds);
            Log("length="+(selected==null ? 0 : selected.Length));
            if (selected==folder+"\\"+other) Log("returned_stale_selection");
            Ensure(submitted && Environment.CurrentDirectory==initial,"state");
            Ensure(mode=="esc" || mode.StartsWith("cancel",StringComparison.Ordinal)
                   ? selected==null : selected==target,"return");
        }
        return 0;
    }

    [STAThread]
    static int Main(string[] args)
    {
        try
        {
            tid=GetCurrentThreadId();
            desktop=args[0];
            CheckThread();
            mode=args[1];
            folder=initial+@"\样本 文件夹";
            basename=File.ReadAllText(Path.Combine(initial,"file.txt"),Encoding.UTF8);
            other="错误选项.mov";
            target=folder+"\\"+basename;
            IntPtr hive=Zero;
            var hkcu=new IntPtr(unchecked((int)0x80000001));
            string temp=Path.Combine(initial,"prefs.dat");
            Ensure(!File.Exists(temp)&&RegLoadAppKey(temp,out hive,0xF003F,1,0)==0,"hive");
            Ensure(RegOverridePredefKey(hkcu,hive)==0,"private");
            try
            {
                Log("private_desktop_and_hive=1");
                return Test(args[2]);
            }
            finally
            {
                RegOverridePredefKey(hkcu,Zero);
                RegCloseKey(hive);
            }
        }
        catch (Exception e)
        {
            Log("exception="+e.GetBaseException().GetType().Name);
            return 3;
        }
    }
}
