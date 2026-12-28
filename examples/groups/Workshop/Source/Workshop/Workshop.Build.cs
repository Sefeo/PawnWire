// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
using UnrealBuildTool;
public class Workshop : ModuleRules
{
    public Workshop(ReadOnlyTargetRules target) : base(target)
    {
        PublicDependencyModuleNames.AddRange(new[]{"Core","CoreUObject","Engine","InputCore"});
    }
}
