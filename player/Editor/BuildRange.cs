using System;
using System.IO;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class BuildRange
{
    public static void BuildWindows()
    {
        string output = Environment.GetEnvironmentVariable("BLITZ_PLAYER_OUTPUT");
        if (String.IsNullOrEmpty(output))
            throw new InvalidOperationException("BLITZ_PLAYER_OUTPUT is required");

        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        new GameObject("Blitz Range").AddComponent<RangeGame>();
        EditorSceneManager.SaveScene(scene, "Assets/Range.unity");
        PlayerSettings.productName = "Blitz Range";
        PlayerSettings.defaultScreenWidth = 1280;
        PlayerSettings.defaultScreenHeight = 760;
        PlayerSettings.fullScreenMode = FullScreenMode.Windowed;
        PlayerSettings.runInBackground = false;
        Directory.CreateDirectory(Path.GetDirectoryName(output));

        var options = new BuildPlayerOptions
        {
            scenes = new[] { "Assets/Range.unity" },
            locationPathName = output,
            target = BuildTarget.StandaloneWindows64,
            options = BuildOptions.None,
        };
        var result = BuildPipeline.BuildPlayer(options);
        if (result.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("Windows player build: " + result.summary.result);
    }
}
