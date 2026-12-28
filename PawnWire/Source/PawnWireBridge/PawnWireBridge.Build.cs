// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
using UnrealBuildTool;

public class PawnWireBridge : ModuleRules
{
    public PawnWireBridge(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        bUseUnity = false;
        PrivateDependencyModuleNames.AddRange(new[] {
            "Core", "CoreUObject", "Engine", "InputCore", "EnhancedInput", "Json", "Slate", "SlateCore", "PawnWire", "GeometryCore", "GeometryFramework", "RenderCore", "NavigationSystem", "GameplayTags", "PhysicsCore", "ApplicationCore", "Projects", "UnrealEd", "EditorFramework", "UMG", "ToolMenus", "LevelEditor"
        });
        PrivateDependencyModuleNames.Add("BlueprintGraph"); // Custom event access lives on the declaring node.
        PublicSystemLibraries.Add("Advapi32.lib");
        SetupIrisSupport(target);    // An actor's identity under Iris.
        bool testHost = System.IO.File.Exists(System.IO.Path.Combine(ModuleDirectory, "Private", "TestHost.marker"));
        // Push-based replicated test class.
        if (testHost) PrivateDependencyModuleNames.Add("NetCore");
        PrivateDefinitions.Add("PW_TEST_HOST=" + (testHost ? "1" : "0"));
    }
}
