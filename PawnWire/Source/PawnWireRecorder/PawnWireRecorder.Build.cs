// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
using UnrealBuildTool;

public class PawnWireRecorder : ModuleRules
{
    public PawnWireRecorder(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        bUseUnity = false;
        PrivateDependencyModuleNames.AddRange(new[] {
            "Core", "CoreUObject", "Engine", "InputCore", "EnhancedInput", "Json", "zlib", "Slate", "SlateCore", "PawnWire", "GameplayTags", "PhysicsCore", "UnrealEd", "LevelEditor", "ToolMenus", "EditorFramework", "ApplicationCore", "Projects"
        });
        bool testHost = System.IO.File.Exists(System.IO.Path.Combine(ModuleDirectory, "Private", "TestHost.marker"));
        PrivateDefinitions.Add("PW_TEST_HOST=" + (testHost ? "1" : "0"));
        if (testHost) PrivateDependencyModuleNames.Add("RenderCore");
    }
}
