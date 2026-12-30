// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
using UnrealBuildTool;

public class PawnWire : ModuleRules
{
    public PawnWire(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        bUseUnity = false;
        bool testHost = System.IO.File.Exists(System.IO.Path.Combine(ModuleDirectory, "Private", "TestHost.marker"));
        PrivateDefinitions.Add("PW_TEST_HOST=" + (testHost ? "1" : "0"));
        PrivateDependencyModuleNames.AddRange(new[] {
            "Core", "CoreUObject", "Engine", "InputCore", "EnhancedInput", "Json", "Slate", "SlateCore", "Projects", "GameplayTags"
        });
        SetupIrisSupport(target);    // An actor's identity under Iris.
    }
}
