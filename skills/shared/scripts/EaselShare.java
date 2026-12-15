import android.content.ClipData;
import android.content.ComponentName;
import android.content.Intent;
import android.net.Uri;
import java.lang.reflect.Method;
import java.util.ArrayList;

public class EaselShare {
    public static void main(String[] args) throws Exception {
        if (args.length < 3) {
            System.err.println("Usage: EaselShare <pkg/cls> <mime> <uri1> [uri2 ...]");
            System.exit(2);
        }
        String compStr = args[0];
        String mime = args[1];
        ArrayList<Uri> uris = new ArrayList<>();
        for (int i = 2; i < args.length; i++) {
            uris.add(Uri.parse(args[i]));
        }

        Intent intent = new Intent();
        if (uris.size() == 1) {
            intent.setAction(Intent.ACTION_SEND);
            intent.putExtra(Intent.EXTRA_STREAM, uris.get(0));
        } else {
            intent.setAction(Intent.ACTION_SEND_MULTIPLE);
            intent.putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris);
        }
        intent.setType(mime);
        intent.setComponent(ComponentName.unflattenFromString(compStr));
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_GRANT_READ_URI_PERMISSION);

        ClipData clip = ClipData.newRawUri("easel", uris.get(0));
        for (int i = 1; i < uris.size(); i++) {
            clip.addItem(new ClipData.Item(uris.get(i)));
        }
        intent.setClipData(clip);

        // Call IActivityManager.startActivityAsUser (same IPC as `am start`, supports ArrayList<Uri>)
        Class<?> amClass = Class.forName("android.app.ActivityManager");
        Object iam = amClass.getMethod("getService").invoke(null);
        Method target = null;
        for (Method m : iam.getClass().getMethods()) {
            if ("startActivityAsUser".equals(m.getName())) {
                int pc = m.getParameterTypes().length;
                if (pc == 11) { target = m; break; }
            }
        }
        if (target == null) {
            for (Method m : iam.getClass().getMethods()) {
                if ("startActivityAsUser".equals(m.getName())) {
                    System.err.println("Candidate: " + m);
                    target = m;
                }
            }
        }
        if (target == null) throw new RuntimeException("startActivityAsUser not found");
        Class<?>[] p = target.getParameterTypes();
        Object[] callArgs = new Object[p.length];
        // (IApplicationThread caller, String callingPackage, String callingFeatureId, Intent intent,
        //  String resolvedType, IBinder resultTo, String resultWho, int requestCode,
        //  int startFlags, ProfilerInfo profilerInfo, Bundle bOptions, int userId) -- or 11 params without callingFeatureId
        if (p.length == 12) {
            callArgs[0] = null;
            callArgs[1] = "com.android.shell";
            callArgs[2] = null;
            callArgs[3] = intent;
            callArgs[4] = mime;
            callArgs[5] = null;
            callArgs[6] = null;
            callArgs[7] = 0;
            callArgs[8] = 0;
            callArgs[9] = null;
            callArgs[10] = null;
            callArgs[11] = 0;
        } else if (p.length == 11) {
            callArgs[0] = null;
            callArgs[1] = "com.android.shell";
            callArgs[2] = intent;
            callArgs[3] = mime;
            callArgs[4] = null;
            callArgs[5] = null;
            callArgs[6] = 0;
            callArgs[7] = 0;
            callArgs[8] = null;
            callArgs[9] = null;
            callArgs[10] = 0;
        } else {
            throw new RuntimeException("Unexpected param count: " + p.length);
        }
        Object ret = target.invoke(iam, callArgs);
        System.out.println("START_RESULT=" + ret);
    }
}