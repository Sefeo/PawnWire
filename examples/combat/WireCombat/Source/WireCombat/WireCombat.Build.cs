// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
using UnrealBuildTool;
public class WireCombat : ModuleRules
{
    public WireCombat(ReadOnlyTargetRules target) : base(target)
    {
        PrivateDependencyModuleNames.AddRange(new[]{"Core","CoreUObject","Engine","Json","PawnWire"});
    }
}
