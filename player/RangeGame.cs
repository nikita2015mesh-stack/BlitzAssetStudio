using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class RangeGame : MonoBehaviour
{
    [Serializable] private sealed class Frame { public float[] vertices; }
    [Serializable] private sealed class Part
    {
        public int group;
        public string texture;
        public float[] vertices, normals, uv;
        public Frame[] frames;
    }
    [Serializable] private sealed class Wheel { public float[] center; public float radius; }
    [Serializable] private sealed class Vehicle
    {
        public string name;
        public float groundOffset, clipSeconds;
        public float[] turretPivot, gunOffset, muzzle, yawLimits, pitchLimits, recoil;
        public Part[] parts;
        public Wheel[] wheels;
    }
    private sealed class Target
    {
        public GameObject item;
        public Vector3 start;
        public int health = 100;
    }

    private static readonly string[] AmmoNames = { "Обычный", "Усиленный", "Лёгкий" };
    private static readonly int[] Damage = { 55, 78, 32 };
    private static readonly float[] ReloadSeconds = { 1.35f, 1.9f, 0.9f };
    private const float Edge = 46f;
    private const int TargetLayer = 8;
    private const int GroundLayer = 9;
    private readonly Dictionary<string, Material> surface = new();
    private readonly List<Target> targets = new();
    private readonly List<(Mesh mesh, Frame[] frames)> animated = new();
    private Vehicle data;
    private string vehicleDirectory, error, verifyPath, photoPath;
    private Shader shader;
    private Camera view;
    private Transform body, turret, gun, barrel;
    private Transform[] wheelObjects;
    private LineRenderer tracer;
    private GUIStyle label, title, outline;
    private float heading, cameraHeading, cameraPitch, yaw, pitch, speed, distance, reload, flash;
    private float recoilTime, clipTime, clock;
    private int ammo, stock, shots, hits;
    private bool aiming;
    private bool mouseCaptured;
    private string feedback = "";

    private static string Option(string key)
    {
        string[] args = Environment.GetCommandLineArgs();
        int index = Array.IndexOf(args, key);
        return index >= 0 && index + 1 < args.Length ? args[index + 1] : "";
    }

    private void Start()
    {
        verifyPath = Option("--verify");
        photoPath = Option("--photo");
        try
        {
            string path = Option("--vehicle");
            if (path.Length == 0)
                path = Path.Combine(Path.GetDirectoryName(Application.dataPath), "Demo", "vehicle.json");
            if (!File.Exists(path))
                throw new IOException("Откройте полигон кнопкой «Управление танком…» в Blitz Asset Studio.");
            vehicleDirectory = Path.GetDirectoryName(Path.GetFullPath(path));
            data = JsonUtility.FromJson<Vehicle>(File.ReadAllText(path));
            if (data?.parts == null || data.parts.Length == 0)
                throw new InvalidDataException("Пакет танка не содержит сеток.");
            shader = Resources.Load<Shader>("BlitzSurface");
            if (shader == null)
                throw new InvalidOperationException("Материал полигона не включён в сборку.");
            BuildTerrain();
            BuildTank();
            BuildTargets();
            BuildCamera();
            ResetRange();
            if (verifyPath.Length == 0)
                CaptureMouse(true);
            if (verifyPath.Length > 0)
                StartCoroutine(Verify());
        }
        catch (Exception exception)
        {
            error = exception.Message;
            Debug.LogException(exception);
            if (verifyPath.Length > 0)
            {
                File.WriteAllText(verifyPath, exception.ToString());
                Application.Quit(1);
            }
        }
    }

    private static Transform Child(string name, Transform parent, Vector3 position)
    {
        Transform item = new GameObject(name).transform;
        item.SetParent(parent, false);
        item.localPosition = position;
        return item;
    }

    private static Vector3 Point(float[] value) => new(value[0], value[1], value[2]);

    private static Vector3[] Points(float[] values)
    {
        var points = new Vector3[values.Length / 3];
        for (int i = 0; i < points.Length; i++)
            points[i] = new Vector3(values[3 * i], values[3 * i + 1], values[3 * i + 2]);
        return points;
    }

    private Material Paint(string textureName, Color color)
    {
        string key = textureName + color;
        if (surface.TryGetValue(key, out Material material))
            return material;
        material = new Material(shader);
        material.SetColor("_Tint", color);
        if (!String.IsNullOrEmpty(textureName) && Path.GetFileName(textureName) == textureName)
        {
            var texture = new Texture2D(2, 2, TextureFormat.RGBA32, true);
            if (texture.LoadImage(File.ReadAllBytes(Path.Combine(vehicleDirectory, textureName))))
            {
                texture.wrapMode = TextureWrapMode.Repeat;
                texture.anisoLevel = 4;
                material.mainTexture = texture;
            }
        }
        surface.Add(key, material);
        return material;
    }

    private void BuildTank()
    {
        body = Child(data.name, transform, Vector3.zero);
        turret = Child("Башня", body, Point(data.turretPivot));
        gun = Child("Орудие", turret, Point(data.gunOffset));
        barrel = Child("Отдача", gun, Vector3.zero);
        var groups = new List<Transform> { body, turret, barrel };
        wheelObjects = new Transform[data.wheels.Length];
        for (int i = 0; i < wheelObjects.Length; i++)
        {
            wheelObjects[i] = Child("Колесо " + (i + 1), body, Point(data.wheels[i].center));
            groups.Add(wheelObjects[i]);
        }
        foreach (Part part in data.parts)
        {
            var mesh = new Mesh { indexFormat = IndexFormat.UInt32, vertices = Points(part.vertices) };
            mesh.normals = Points(part.normals);
            var uv = new Vector2[mesh.vertexCount];
            for (int i = 0; i < uv.Length; i++)
                uv[i] = new Vector2(part.uv[2 * i], part.uv[2 * i + 1]);
            mesh.uv = uv;
            mesh.SetIndices(Enumerable.Range(0, mesh.vertexCount).ToArray(), MeshTopology.Triangles, 0);
            var piece = Child("Сетка", groups[part.group], Vector3.zero).gameObject;
            piece.AddComponent<MeshFilter>().sharedMesh = mesh;
            piece.AddComponent<MeshRenderer>().sharedMaterial = Paint(part.texture, Color.white);
            if (part.frames.Length > 0)
                animated.Add((mesh, part.frames));
        }
    }

    private static float Height(float x, float z)
    {
        return 2.3f * Mathf.Exp(-((x - 22) * (x - 22) + (z - 14) * (z - 14)) / 160)
             + 1.65f * Mathf.Exp(-((x + 23) * (x + 23) + (z + 10) * (z + 10)) / 130);
    }

    private void BuildTerrain()
    {
        const int width = (int)Edge * 2 + 1;
        var vertices = new Vector3[width * width];
        var strips = Enumerable.Range(0, 5).Select(_ => new List<int>()).ToArray();
        for (int z = 0; z < width; z++)
        for (int x = 0; x < width; x++)
            vertices[z * width + x] = new Vector3(x - Edge, Height(x - Edge, z - Edge), z - Edge);
        for (int z = 0; z < width - 1; z++)
        for (int x = 0; x < width - 1; x++)
        {
            float px = x - Edge, pz = z - Edge;
            float road = Mathf.Abs(new Vector2(px / 28, pz / 30).magnitude - 1) * 28;
            bool border = Mathf.Max(Mathf.Abs(px), Mathf.Abs(pz)) >= 43;
            int kind = border || road is > 3.2f and < 4.3f ? 4 :
                road <= 3.2f || Mathf.Abs(px) < 3 && Mathf.Abs(pz) < 30 ? 3 : (x * 281 + z * 89 + x * z * 31) % 3;
            int a = z * width + x;
            strips[kind].AddRange(new[] { a, a + width, a + 1, a + 1, a + width, a + width + 1 });
        }
        var mesh = new Mesh { vertices = vertices, subMeshCount = strips.Length };
        for (int i = 0; i < strips.Length; i++)
            mesh.SetTriangles(strips[i], i);
        mesh.RecalculateNormals();
        var ground = Child("Полигон", transform, Vector3.zero).gameObject;
        ground.layer = GroundLayer;
        ground.AddComponent<MeshFilter>().sharedMesh = mesh;
        ground.AddComponent<MeshCollider>().sharedMesh = mesh;
        ground.AddComponent<MeshRenderer>().sharedMaterials = new[] {
            Paint("", new Color(.26f, .34f, .19f)), Paint("", new Color(.30f, .37f, .22f)),
            Paint("", new Color(.28f, .36f, .21f)), Paint("", new Color(.49f, .43f, .30f)),
            Paint("", new Color(.72f, .62f, .38f)),
        };
    }

    private void BuildTargets()
    {
        int index = 0;
        foreach (var point in new[] { new Vector2(0, 8), new Vector2(-18, 19), new Vector2(17, 26),
                                      new Vector2(24, -4), new Vector2(-24, 1) })
        {
            var plate = GameObject.CreatePrimitive(PrimitiveType.Cube);
            plate.name = "Мишень " + ++index;
            plate.transform.position = new Vector3(point.x, Height(point.x, point.y) + 2.4f, point.y);
            plate.transform.localScale = new Vector3(2.5f, 2.5f, 0.35f);
            plate.transform.rotation = Quaternion.LookRotation(new Vector3(point.x, 0, point.y + 18));
            plate.GetComponent<Renderer>().sharedMaterial = Paint("", new Color(.96f, .31f, .08f));
            plate.layer = TargetLayer;
            targets.Add(new Target { item = plate, start = plate.transform.position });
        }
        tracer = new GameObject("Трассер").AddComponent<LineRenderer>();
        tracer.positionCount = 2;
        tracer.startWidth = .065f;
        tracer.endWidth = .025f;
        tracer.sharedMaterial = Paint("", new Color(1f, .75f, .18f));
        tracer.enabled = false;
    }

    private void BuildCamera()
    {
        view = new GameObject("Камера полигона").AddComponent<Camera>();
        view.clearFlags = CameraClearFlags.SolidColor;
        view.backgroundColor = new Color(.36f, .49f, .57f);
        view.nearClipPlane = .06f;
        view.farClipPlane = 250f;
    }

    private void ResetRange()
    {
        heading = cameraHeading = cameraPitch = yaw = pitch = speed = distance = reload = flash = 0;
        recoilTime = clipTime = clock = 0;
        ammo = shots = hits = 0;
        stock = 36;
        feedback = "";
        aiming = false;
        body.position = new Vector3(0, 0, -18);
        foreach (Target target in targets)
        {
            target.health = 100;
            target.item.SetActive(true);
            target.item.transform.position = target.start;
        }
        tracer.enabled = false;
        PlaceTank(0, 0, 0, 1);
    }

    private static int Axis(KeyCode positive, KeyCode negative) =>
        (Input.GetKey(positive) ? 1 : 0) - (Input.GetKey(negative) ? 1 : 0);

    private void CaptureMouse(bool captured)
    {
        mouseCaptured = captured;
        Cursor.lockState = captured ? CursorLockMode.Locked : CursorLockMode.None;
        Cursor.visible = !captured;
    }

    private void OnApplicationFocus(bool focused)
    {
        if (!focused && mouseCaptured)
            CaptureMouse(false);
    }

    private void Update()
    {
        if (error != null || body == null || verifyPath.Length > 0)
            return;
        float dt = Mathf.Min(Time.deltaTime, .1f);
        if (Input.GetKeyDown(KeyCode.Escape))
        {
            if (mouseCaptured)
                CaptureMouse(false);
            else
                Application.Quit();
        }
        if (Input.GetKeyDown(KeyCode.Backspace))
            ResetRange();
        if (Input.GetKeyDown(KeyCode.R) && stock > 0)
            reload = ReloadSeconds[ammo];
        if (Input.GetKeyDown(KeyCode.V))
            clipTime = data.clipSeconds > 0 ? .001f : 0;
        for (int i = 0; i < AmmoNames.Length; i++)
            if (Input.GetKeyDown((KeyCode)((int)KeyCode.Alpha1 + i)) && i != ammo)
            {
                ammo = i;
                reload = ReloadSeconds[ammo];
            }
        bool click = Input.GetMouseButtonDown(0);
        bool captureClick = click && !mouseCaptured;
        if (captureClick)
            CaptureMouse(true);
        aiming = mouseCaptured && Input.GetMouseButton(1);
        float turn = Axis(KeyCode.RightArrow, KeyCode.LeftArrow) * 55f * dt;
        float elevate = Axis(KeyCode.DownArrow, KeyCode.UpArrow) * 34f * dt;
        if (mouseCaptured)
        {
            turn += Input.GetAxisRaw("Mouse X") * 2.6f;
            elevate -= Input.GetAxisRaw("Mouse Y") * 2.1f;
        }
        bool brake = Input.GetKey(KeyCode.LeftShift) || Input.GetKey(KeyCode.RightShift);
        UpdateVehicle(dt, Axis(KeyCode.W, KeyCode.S), Axis(KeyCode.D, KeyCode.A), brake, turn, elevate);
        if (click && !captureClick || Input.GetKeyDown(KeyCode.Space))
            Fire();
    }

    private void UpdateVehicle(float dt, int throttle, int steer, bool brake, float turn, float elevate)
    {
        float desired = brake ? 0f : throttle * (throttle >= 0 ? 8f : 3.5f);
        speed = Mathf.MoveTowards(speed, desired, (brake ? 11 : 4) * dt);
        heading += steer * 51f * dt;
        float dx = Mathf.Sin(heading * Mathf.Deg2Rad) * speed * dt;
        float dz = Mathf.Cos(heading * Mathf.Deg2Rad) * speed * dt;
        cameraHeading = Mathf.DeltaAngle(0, cameraHeading + turn);
        cameraPitch = Mathf.Clamp(cameraPitch + elevate, -27f, 50f);
        yaw = Mathf.DeltaAngle(heading, cameraHeading);
        if (data.yawLimits[1] - data.yawLimits[0] >= 359)
            yaw = Mathf.DeltaAngle(0, yaw);
        else
            yaw = Mathf.Clamp(yaw, data.yawLimits[0], data.yawLimits[1]);
        pitch = Mathf.Clamp(cameraPitch, data.pitchLimits[0], data.pitchLimits[1]);
        reload = Mathf.Max(0, reload - dt);
        flash = Mathf.Max(0, flash - dt);
        tracer.enabled = flash > 0;
        if (recoilTime > 0)
            recoilTime += dt;
        if (clipTime > 0)
        {
            clipTime += dt;
            float phase = Mathf.Clamp01(clipTime / data.clipSeconds);
            foreach (var animation in animated)
            {
                int frame = Mathf.Min(animation.frames.Length - 1, Mathf.FloorToInt(phase * animation.frames.Length));
                animation.mesh.vertices = Points(animation.frames[frame].vertices);
                animation.mesh.RecalculateNormals();
            }
            if (phase >= 1)
                clipTime = 0;
        }
        clock += dt;
        if (targets[3].health > 0)
            targets[3].item.transform.position = targets[3].start + Vector3.forward * (3f * Mathf.Sin(clock * .78f));
        PlaceTank(dx, dz, dt, Mathf.Min(1, 7f * dt));
    }

    private void PlaceTank(float dx, float dz, float dt, float blend)
    {
        Vector3 next = body.position + new Vector3(dx, 0, dz);
        if (Mathf.Abs(next.x) > 43 || Mathf.Abs(next.z) > 43)
            speed = 0;
        float x = Mathf.Clamp(next.x, -43, 43);
        float z = Mathf.Clamp(next.z, -43, 43);
        distance += speed * dt;
        body.position = new Vector3(x, Height(x, z) + data.groundOffset, z);
        body.rotation = Quaternion.Euler(0, heading, 0);
        turret.localRotation = Quaternion.Euler(0, yaw, 0);
        gun.localRotation = Quaternion.Euler(pitch, 0, 0);
        for (int i = 0; i < wheelObjects.Length; i++)
            wheelObjects[i].localRotation = Quaternion.Euler(distance / data.wheels[i].radius * Mathf.Rad2Deg, 0, 0);
        float back = Mathf.Max(.001f, data.recoil[1]);
        float forward = Mathf.Max(.001f, data.recoil[2]);
        float kick = recoilTime <= back ? recoilTime / back : 1 - (recoilTime - back) / forward;
        if (kick < 0)
            recoilTime = 0;
        barrel.localPosition = Vector3.back * data.recoil[0] * Mathf.Clamp01(kick);
        if (aiming)
        {
            view.fieldOfView = 31f;
            view.transform.SetPositionAndRotation(barrel.TransformPoint(Point(data.muzzle)), gun.rotation);
        }
        else
        {
            view.fieldOfView = 57f;
            Vector3 anchor = body.position + Vector3.up * 1.8f;
            Quaternion orbit = Quaternion.Euler(cameraPitch + 15f, cameraHeading, 0);
            Vector3 position = anchor - orbit * Vector3.forward * 12.5f + orbit * Vector3.right * 2.8f;
            position.y = Mathf.Max(position.y, Height(position.x, position.z) + 1.2f);
            view.transform.position = Vector3.Lerp(view.transform.position, position, blend);
            view.transform.LookAt(anchor + orbit * Vector3.forward * 4f);
        }
    }

    private bool Fire()
    {
        if (reload > 0 || stock <= 0)
            return false;
        stock--;
        shots++;
        reload = ReloadSeconds[ammo];
        recoilTime = .001f;
        Vector3 start = barrel.TransformPoint(Point(data.muzzle));
        Vector3 direction = gun.forward;
        Vector3 end = start + direction * 140;
        feedback = "Мимо";
        Physics.SyncTransforms();
        if (Physics.Raycast(start, direction, out RaycastHit impact, 140, (1 << GroundLayer) | (1 << TargetLayer)))
        {
            end = impact.point;
            Target target = targets.Find(item => item.item == impact.collider.gameObject);
            if (target != null)
            {
                target.health = Mathf.Max(0, target.health - Damage[ammo]);
                hits++;
                feedback = target.health > 0 ? "Попадание · " + target.health + "%" : "Мишень поражена";
                target.item.SetActive(target.health > 0);
            }
        }
        tracer.SetPosition(0, start);
        tracer.SetPosition(1, end);
        flash = .16f;
        tracer.enabled = true;
        return true;
    }

    private void OnGUI()
    {
        label ??= new GUIStyle(GUI.skin.label) { fontSize = 17, normal = { textColor = Color.white } };
        title ??= new GUIStyle(label) { fontSize = 25, fontStyle = FontStyle.Bold };
        outline ??= new GUIStyle(label) { fontSize = 30, alignment = TextAnchor.MiddleCenter };
        if (error != null)
        {
            GUI.Label(new Rect(30, 30, Screen.width - 60, 110), error, title);
            return;
        }
        if (body == null)
            return;
        GUI.Box(new Rect(15, 15, 420, 108), "");
        GUI.Label(new Rect(28, 20, 395, 36), data.name, title);
        string status = stock == 0 ? "Боекомплект пуст" : reload > 0 ? $"Заряжание {reload:F1} с" : "Готов";
        GUI.Label(new Rect(29, 59, 395, 24), $"{AmmoNames[ammo]}   {stock} шт.   {status}", label);
        GUI.Label(new Rect(29, 85, 395, 25), $"Цели {targets.Count(t => t.health == 0)}/{targets.Count}   Попадания {hits}/{shots}   {feedback}", label);
        GUI.Box(new Rect(15, Screen.height - 65, 760, 53), "");
        GUI.Label(new Rect(26, Screen.height - 65, 740, 25),
                  "WASD движение   Shift тормоз   Мышь камера и башня   ПКМ прицел   ЛКМ / Пробел выстрел", label);
        GUI.Label(new Rect(26, Screen.height - 40, 740, 25),
                  "1–3 снаряды   R перезарядка   V клип   Backspace сброс   Esc отпустить мышь", label);
        var point = view.WorldToScreenPoint(barrel.TransformPoint(Point(data.muzzle)) + gun.forward * 30f);
        if (point.z > 0)
            GUI.Label(new Rect(point.x - 16, Screen.height - point.y - 16, 32, 32), "+", outline);
    }

    private System.Collections.IEnumerator Verify()
    {
        yield return null;
        try
        {
            if (data.parts.Length == 0 || !surface.Values.Any(material => material.mainTexture is Texture2D))
                throw new InvalidOperationException("Vehicle textures are missing");
            for (int i = 0; i < 50; i++)
                UpdateVehicle(.02f, 1, 0, false, .5f, 0);
            if (body.position.z < -17 || Mathf.Abs(yaw) < 20)
                throw new InvalidOperationException($"Movement or turret rotation failed: z={body.position.z}, yaw={yaw}");
            float previousAngle = turret.eulerAngles.y;
            for (int i = 0; i < 30; i++)
                UpdateVehicle(.02f, 0, 1, false, 0, 0);
            if (Mathf.Abs(Mathf.DeltaAngle(previousAngle, turret.eulerAngles.y)) > .2f || heading < 20f)
                throw new InvalidOperationException("The turret lost the camera heading as the hull turned");
            ResetRange();
            if (!Fire() || targets[0].health != 45 || Fire())
                throw new InvalidOperationException($"Firing, hit detection or reload failed: HP={targets[0].health}, hits={hits}");
            for (int i = 0; i < 80; i++)
                UpdateVehicle(.02f, 0, 0, false, 0, 0);
            if (!Fire() || targets[0].health != 0)
                throw new InvalidOperationException("Second shot did not clear the target");
            ResetRange();
        }
        catch (Exception exception)
        {
            File.WriteAllText(verifyPath, exception.ToString());
            Application.Quit(1);
            yield break;
        }
        if (photoPath.Length > 0)
        {
            yield return new WaitForEndOfFrame();
            ScreenCapture.CaptureScreenshot(photoPath);
            yield return new WaitForSecondsRealtime(.8f);
        }
        File.WriteAllText(verifyPath, $"OK: {data.parts.Length} meshes, {wheelObjects.Length} wheels, textures, movement, turret, hits and reload");
        Application.Quit(0);
    }
}
