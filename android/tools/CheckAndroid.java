// Helper of scripts/check-android.sh, run as a single-file program:  java -cp asm.jar CheckAndroid.java <command> …
//   stub  <api.txt> <android-all.jar> <out.jar>
//         The platform jar from Maven Central holds Android's hidden API too, which the real SDK's android.jar does not:
//         code would compile here and fail in Gradle (or the other way round, when a star import picks up a hidden class).
//         This writes a copy with only the classes and members listed in AOSP's public signature file.
//   since <minSdk> <level>=<api.txt>… -- <classes dir> <classpath jar>…
//         Finds calls to platform API that is newer than minSdk and not behind a Build.VERSION.SDK_INT check
//         (what Android lint calls NewApi). Exit status 1 when there are any.
//   manifest <AndroidManifest.xml> <namespace> <api.txt> <classes dir or jar>…
//         Checks that the classes named in the manifest exist, can be created by the system and are of the right kind, and that
//         the permissions are spelled as in the platform. aapt2 checks the resources, but knows nothing about classes.
import java.io.*;
import java.net.*;
import java.nio.file.*;
import java.util.*;
import java.util.jar.*;
import java.util.stream.*;
import java.util.zip.*;
import org.objectweb.asm.*;
import org.objectweb.asm.Type;

public class CheckAndroid {
    /** One class of a signature file. Members are "name/number of parameters" for methods, "name" for fields. */
    static class Cls { final List<String> supers = new ArrayList<>(); final Set<String> members = new HashSet<>(); final Map<String, List<String[]>> params = new HashMap<>(); }

    // ---------- signature file ("format 2.0", Java-like) ----------
    static Map<String, Cls> parse(String file) throws IOException {
        Map<String, Cls> out = new HashMap<>();
        String pkg = ""; Cls c = null; String simple = "";
        for (String raw : Files.readAllLines(Path.of(file))) {
            String l = raw.strip();
            if (l.isEmpty() || l.startsWith("//") || l.equals("}")) continue;
            l = dropAnnotations(l);
            if (l.startsWith("package ")) { pkg = l.substring(8, l.indexOf(" {")).strip().replace('.', '/') + "/"; continue; }
            if (l.endsWith("{")) {
                String[] w = dropGenerics(l).replace(",", " ").split("\\s+");
                int i = 0; while (!w[i].matches("class|interface|enum|@interface")) i++;
                simple = w[i + 1]; c = new Cls(); out.put(pkg + simple.replace('.', '$'), c);
                for (int k = i + 2; k < w.length; k++) if (!w[k].matches("extends|implements|\\{")) c.supers.add(w[k]);
                continue;
            }
            if (c == null) continue;
            if (l.startsWith("method ") || l.startsWith("ctor ")) {
                l = dropGenerics(l); int p = l.indexOf('('), q = l.lastIndexOf(')');
                String args = l.substring(p + 1, q).strip(), head = l.substring(0, p).strip();
                String[] ps = args.isEmpty() ? new String[0] : args.replace("...", "[]").split("\\s*,\\s*");
                String key = (l.startsWith("ctor ") ? "<init>" : head.substring(head.lastIndexOf(' ') + 1)) + "/" + ps.length;
                c.members.add(key); c.params.computeIfAbsent(key, k -> new ArrayList<>()).add(ps);
            } else if (l.startsWith("field ") || l.startsWith("enum_constant ")) {
                String s = l.split("[=;]")[0].strip(); c.members.add(s.substring(s.lastIndexOf(' ') + 1));
            }
        }
        // names of superclasses are written as in source ("android.app.Notification.Builder"): turn them into binary names
        for (Cls k : out.values()) k.supers.replaceAll(s -> binary(s, out.keySet()));
        return out;
    }
    static String binary(String s, Set<String> known) {
        String b = s.replace('.', '/');
        while (!known.contains(b) && b.contains("/")) { int i = b.lastIndexOf('/'); String t = b.substring(0, i) + "$" + b.substring(i + 1); if (known.contains(t)) return t; b = t; }
        return known.contains(b) ? b : s.replace('.', '/');
    }
    static String dropAnnotations(String l) {
        StringBuilder o = new StringBuilder();
        for (int i = 0; i < l.length(); i++) {
            char ch = l.charAt(i);
            if (ch != '@' || l.startsWith("@interface", i)) { o.append(ch); continue; }
            while (i < l.length() && !Character.isWhitespace(l.charAt(i)) && l.charAt(i) != '(' && l.charAt(i) != ',' && l.charAt(i) != ')') i++;
            if (i < l.length() && l.charAt(i) == '(') {
                int depth = 0; boolean str = false;
                for (; i < l.length(); i++) { char x = l.charAt(i); if (x == '"' && l.charAt(i - 1) != '\\') str = !str; if (str) continue; if (x == '(') depth++; if (x == ')' && --depth == 0) break; }
            } else i--;
        }
        return o.toString().replaceAll("\\s+", " ").strip();
    }
    static String dropGenerics(String l) {
        StringBuilder o = new StringBuilder(); int d = 0;
        for (char ch : l.toCharArray()) { if (ch == '<') d++; else if (ch == '>') d--; else if (d == 0) o.append(ch); }
        return o.toString().replaceAll("\\s+", " ");
    }

    // ---------- stub ----------
    static boolean listed(Cls c, String m, Type[] a) {
        for (String[] ps : c.params.getOrDefault(m + "/" + a.length, List.of())) {
            boolean ok = true;
            for (int i = 0; i < a.length && ok; i++) {
                String want = ps[i].strip(), got = a[i].getClassName().replace('$', '.');
                // java.lang classes are written without their package; a name in capitals is a type variable, whose erasure is not in the text
                ok = want.replace("[]", "").matches("[A-Z][A-Z0-9]*") || want.equals(got) || ("java.lang." + want).equals(got);
            }
            if (ok) return true;
        }
        return false;
    }
    static void stub(String api, String in, String out) throws IOException {
        Map<String, Cls> pub = parse(api);
        try (JarFile jar = new JarFile(in)) {
            // a public class may extend a hidden one: keep those, or the compiler could not follow the hierarchy
            Set<String> keep = new HashSet<>(pub.keySet()); Deque<String> todo = new ArrayDeque<>(pub.keySet());
            while (!todo.isEmpty()) {
                ZipEntry e = jar.getEntry(todo.pop() + ".class"); if (e == null) continue;
                ClassReader r = new ClassReader(jar.getInputStream(e).readAllBytes());
                List<String> up = new ArrayList<>(List.of(r.getInterfaces())); if (r.getSuperName() != null) up.add(r.getSuperName());
                for (String s : up) if (jar.getEntry(s + ".class") != null && keep.add(s)) todo.add(s);
            }
            int n = 0;
            try (ZipOutputStream z = new ZipOutputStream(new BufferedOutputStream(new FileOutputStream(out)))) {
                z.setLevel(1);
                for (String name : new TreeSet<>(keep)) {
                    ZipEntry e = jar.getEntry(name + ".class"); if (e == null) continue;
                    Cls c = pub.get(name);
                    ClassReader r = new ClassReader(jar.getInputStream(e).readAllBytes()); ClassWriter w = new ClassWriter(0);
                    r.accept(new ClassVisitor(Opcodes.ASM9, w) {
                        @Override public MethodVisitor visitMethod(int acc, String m, String d, String sig, String[] ex) {
                            return (acc & (Opcodes.ACC_PUBLIC | Opcodes.ACC_PROTECTED)) == 0
                                // of a hidden parent only what is implemented there: nobody outside the platform could implement the rest
                                || (c != null ? !listed(c, m, Type.getArgumentTypes(d)) : (acc & Opcodes.ACC_ABSTRACT) != 0) ? null : super.visitMethod(acc, m, d, sig, ex); }
                        @Override public FieldVisitor visitField(int acc, String f, String d, String sig, Object v) {
                            return c != null && !c.members.contains(f) ? null : super.visitField(acc, f, d, sig, v); }
                        @Override public void visitInnerClass(String i, String o, String s, int acc) { if (keep.contains(i)) super.visitInnerClass(i, o, s, acc); }
                    }, ClassReader.SKIP_CODE | ClassReader.SKIP_DEBUG);
                    z.putNextEntry(new ZipEntry(name + ".class")); z.write(w.toByteArray()); z.closeEntry(); n++;
                }
            }
            System.out.println("public API stub: " + n + " classes");
        }
    }

    // ---------- since ----------
    static final TreeMap<Integer, Map<String, Cls>> API = new TreeMap<>();
    static final Map<String, Cls> OWN = new HashMap<>();
    static URLClassLoader cp;
    /** a class that is not part of the platform (app, androidx, Capacitor, Kotlin), null when it is not on the class path */
    static Cls own(String c) {
        if (OWN.containsKey(c)) return OWN.get(c);
        Cls k = null;
        try (InputStream i = cp.getResourceAsStream(c + ".class")) {
            if (i != null) {
                Cls n = k = new Cls();
                new ClassReader(i.readAllBytes()).accept(new ClassVisitor(Opcodes.ASM9) {
                    @Override public void visit(int v, int acc, String x, String s, String sup, String[] ifs) { if (sup != null) n.supers.add(sup); n.supers.addAll(List.of(ifs)); }
                    @Override public MethodVisitor visitMethod(int acc, String m, String d, String s, String[] ex) { n.members.add(m + "/" + Type.getArgumentTypes(d).length); return null; }
                    @Override public FieldVisitor visitField(int acc, String f, String d, String s, Object v) { n.members.add(f); return null; }
                }, ClassReader.SKIP_CODE);
            }
        } catch (IOException e) { /* unknown class */ }
        OWN.put(c, k); return k;
    }
    static boolean has(Map<String, Cls> a, String c, String m) { Cls k = a.get(c); if (k == null) return false; if (m == null || k.members.contains(m)) return true; for (String s : k.supers) if (has(a, s, m)) return true; return false; }
    static final int NEVER = 999;
    /** first level that has the class (m == null) or member; 0 = not a platform API; NEVER = hidden, or in the JDK but not in Android */
    static int since(String owner, String m) {
        Map<String, Cls> top = API.lastEntry().getValue();
        if (!top.containsKey(owner)) { if (owner.startsWith("java/") || owner.startsWith("android/")) return NEVER; 
            Cls k = own(owner); if (m == null || k == null || k.members.contains(m)) return 0;
            int best = NEVER; for (String s : k.supers) best = Math.min(best, since(s, m)); return best; }
        for (var e : API.entrySet()) if (has(e.getValue(), owner, m)) return e.getKey();
        return has(top, "java/lang/Object", m) ? 0 : NEVER;
    }
    record Use(int level, String what) {}
    /** guard: highest Android version this method checks for or is annotated with (@RequiresApi). Its callers then have to check. */
    static class Meth { final List<Use> uses = new ArrayList<>(); int guard = 0, requires = 0; }
    static final TreeMap<String, Meth> METHODS = new TreeMap<>();
    static Meth meth(String key) { return METHODS.computeIfAbsent(key, k -> new Meth()); }
    interface Level { void set(int v); }
    static AnnotationVisitor requiresApi(String d, Level l) {
        return !d.equals("Landroidx/annotation/RequiresApi;") ? null : new AnnotationVisitor(Opcodes.ASM9) { @Override public void visit(String n, Object v) { l.set((Integer) v); } };
    }

    static int since(int min, String[] a) throws IOException {
        int i = 2; for (; !a[i].equals("--"); i++) { String[] kv = a[i].split("=", 2); API.put(Integer.parseInt(kv[0]), parse(kv[1])); }
        Path dir = Path.of(a[i + 1]); List<URL> urls = new ArrayList<>(List.of(dir.toUri().toURL()));
        for (int k = i + 2; k < a.length; k++) urls.add(Path.of(a[k]).toUri().toURL());
        cp = new URLClassLoader(urls.toArray(new URL[0]), null);
        Map<String, String> outer = new HashMap<>(); Map<String, Integer> classLevel = new HashMap<>();
        List<ClassReader> classes = new ArrayList<>();
        try (Stream<Path> w = Files.walk(dir)) { for (Path f : w.filter(p -> p.toString().endsWith(".class")).sorted().toList()) classes.add(new ClassReader(Files.readAllBytes(f))); }
        // first what the app itself declares: annotations, SDK_INT checks, where a class was written
        for (ClassReader r : classes) { String cn = r.getClassName(); r.accept(new ClassVisitor(Opcodes.ASM9) {
            @Override public void visitOuterClass(String o, String m, String d) { if (m != null) outer.put(cn, o + "." + m + d); }
            @Override public AnnotationVisitor visitAnnotation(String d, boolean v) { return requiresApi(d, x -> classLevel.put(cn, x)); }
            @Override public MethodVisitor visitMethod(int acc, String m, String d, String s, String[] ex) {
                Meth k = meth(cn + "." + m + d);
                return new MethodVisitor(Opcodes.ASM9) {
                    boolean sdk = false;
                    @Override public AnnotationVisitor visitAnnotation(String x, boolean v) { return requiresApi(x, l -> { k.requires = l; k.guard = Math.max(k.guard, l); }); }
                    @Override public void visitFieldInsn(int op, String o, String n, String t) { sdk = o.equals("android/os/Build$VERSION") && n.equals("SDK_INT"); }
                    @Override public void visitIntInsn(int op, int v) { if (sdk) k.guard = Math.max(k.guard, v); sdk = false; }
                };
            }
        }, 0); }
        for (var e : classLevel.entrySet()) for (var m : METHODS.entrySet()) if (m.getKey().startsWith(e.getKey() + ".")) { m.getValue().guard = Math.max(m.getValue().guard, e.getValue()); m.getValue().requires = Math.max(m.getValue().requires, e.getValue()); }
        // the accessor an inner class calls stands for the private method behind it
        for (var m : METHODS.entrySet()) { String k = m.getKey(); int x = k.indexOf(".access$"); if (x < 0) continue;
            String to = k.substring(0, x + 1) + k.substring(x + 8, k.indexOf('(')) + "(";
            for (var n : METHODS.tailMap(to).entrySet()) { if (!n.getKey().startsWith(to)) break; m.getValue().requires = m.getValue().guard = Math.max(m.getValue().guard, n.getValue().requires); } }
        // then every use of something newer than minSdk
        for (ClassReader r : classes) { String cn = r.getClassName(); r.accept(new ClassVisitor(Opcodes.ASM9) {
            void note(String key, int lvl, String what) { if (lvl > min) meth(key).uses.add(new Use(lvl, what.replace('/', '.'))); }
            @Override public void visit(int v, int acc, String n, String s, String sup, String[] ifs) {
                String key = cn + ".<class>"; meth(key).guard = classLevel.getOrDefault(cn, 0);
                note(key, since(sup, null), sup); for (String x : ifs) note(key, since(x, null), x); }
            @Override public MethodVisitor visitMethod(int acc, String m, String d, String s, String[] ex) {
                String key = cn + "." + m + d;
                return new MethodVisitor(Opcodes.ASM9) {
                    @Override public void visitFieldInsn(int op, String o, String n, String t) { note(key, since(o, n), o + "." + n); }
                    @Override public void visitMethodInsn(int op, String o, String n, String t, boolean itf) {
                        Meth own = METHODS.get(o + "." + n + t); note(key, own != null ? (o.equals(cn) && n.equals("<init>") ? 0 : own.requires) : since(o, n + "/" + Type.getArgumentTypes(t).length), o + "." + n + "()"); }
                    @Override public void visitTypeInsn(int op, String t) { if (!t.startsWith("[")) note(key, since(t, null), t); }
                };
            }
        }, 0); }
        int bad = 0; Set<String> newer = new TreeSet<>();
        for (var e : METHODS.entrySet()) for (Use u : e.getValue().uses) {
            newer.add(u.what + " (" + u.level + ")");
            // the check may be in the method itself, in the method a lambda was written in, or around an anonymous class
            String k = e.getKey(); int g = e.getValue().guard, hops = 0;
            while (g < u.level && hops++ < 6) {
                int par = k.indexOf('('), dot = k.lastIndexOf('.', par < 0 ? k.length() : par), x = k.indexOf("$lambda$", dot); String cls = k.substring(0, dot);
                if (x > 0) { k = k.substring(0, x) + "("; for (var m : METHODS.tailMap(k).entrySet()) { if (!m.getKey().startsWith(k)) break; g = Math.max(g, m.getValue().guard); } k += ")"; }
                else if (outer.containsKey(cls)) { k = outer.get(cls); g = Math.max(g, METHODS.containsKey(k) ? METHODS.get(k).guard : 0); }
                else break;
            }
            if (g < u.level) { bad++; System.out.println("error: " + e.getKey().replace('/', '.') + " uses " + u.what + (u.level == NEVER ? ", which is not in Android's public API" : ", which needs Android API " + u.level + " (minSdk " + min + "), without an SDK_INT check")); }
        }
        System.out.println("newer than minSdk " + min + ": " + newer.size() + " APIs" + (bad == 0 ? ", every use is behind an SDK_INT check" : ""));
        return bad;
    }

    // ---------- manifest ----------
    static int manifest(String[] a) throws Exception {
        String ns = "http://schemas.android.com/apk/res/android", api = Files.readString(Path.of(a[3])); int bad = 0;
        List<URL> urls = new ArrayList<>(); for (int k = 4; k < a.length; k++) urls.add(Path.of(a[k]).toUri().toURL());
        cp = new URLClassLoader(urls.toArray(new URL[0]), null);
        var f = javax.xml.parsers.DocumentBuilderFactory.newInstance(); f.setNamespaceAware(true);
        var doc = f.newDocumentBuilder().parse(new File(a[1]));
        Map<String, String> kinds = Map.of("activity", "android/app/Activity", "service", "android/app/Service", "receiver", "android/content/BroadcastReceiver", "provider", "android/content/ContentProvider", "application", "android/app/Application");
        for (var kind : new TreeMap<>(kinds).entrySet()) {
            var l = doc.getElementsByTagName(kind.getKey());
            for (int i = 0; i < l.getLength(); i++) {
                String n = ((org.w3c.dom.Element) l.item(i)).getAttributeNS(ns, "name");
                if (n.isEmpty()) { if (kind.getKey().equals("application")) continue; bad++; System.out.println("error: AndroidManifest.xml: <" + kind.getKey() + "> without a name"); continue; }
                String cls = (n.startsWith(".") ? a[2] + n : n.contains(".") ? n : a[2] + "." + n).replace('.', '/'), up = cls; boolean[] ctor = { false };
                byte[] b = bytes(cls); if (b == null) { bad++; System.out.println("error: AndroidManifest.xml: class " + cls.replace('/', '.') + " does not exist"); continue; }
                new ClassReader(b).accept(new ClassVisitor(Opcodes.ASM9) { @Override public MethodVisitor visitMethod(int acc, String m, String d, String s, String[] ex) { if (m.equals("<init>") && d.equals("()V") && (acc & Opcodes.ACC_PUBLIC) != 0) ctor[0] = true; return null; } }, 0);
                while (up != null && !up.equals(kind.getValue())) { byte[] x = bytes(up); up = x == null ? null : new ClassReader(x).getSuperName(); }
                if (up == null) { bad++; System.out.println("error: AndroidManifest.xml: " + cls.replace('/', '.') + " is not a " + kind.getKey()); }
                if (!ctor[0]) { bad++; System.out.println("error: AndroidManifest.xml: " + cls.replace('/', '.') + " has no public constructor without parameters"); }
            }
        }
        var l = doc.getElementsByTagName("uses-permission");
        for (int i = 0; i < l.getLength(); i++) {
            String n = ((org.w3c.dom.Element) l.item(i)).getAttributeNS(ns, "name");
            if (n.startsWith("android.permission.") && !api.contains("\"" + n + "\"")) { bad++; System.out.println("error: AndroidManifest.xml: Android has no permission " + n); }
        }
        return bad;
    }
    static byte[] bytes(String cls) throws IOException { try (InputStream in = cp.getResourceAsStream(cls + ".class")) { return in == null ? null : in.readAllBytes(); } }

    public static void main(String[] a) throws Exception {
        if (a[0].equals("stub")) stub(a[1], a[2], a[3]);
        else if (a[0].equals("since")) System.exit(since(Integer.parseInt(a[1]), a) > 0 ? 1 : 0);
        else if (a[0].equals("manifest")) System.exit(manifest(a) > 0 ? 1 : 0);
        else throw new IllegalArgumentException(a[0]);
    }
}
