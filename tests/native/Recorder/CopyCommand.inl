// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#include "Misc/AutomationTest.h"
#include "WireVersions.h"

// Copy command, for paths that PowerShell could misread. tests/test_versions.py reads the same rows: it compares them
// with the Python side and runs each command in PowerShell. Columns: the project, pw without its extension, the command.
struct FCopyCase { const TCHAR* Project; const TCHAR* Cli; const TCHAR* Command; };
static const FCopyCase CopyCases[] = {
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/PawnWire/CLI/pw"),TEXT("./Plugins/PawnWire/CLI/pw")},
    {TEXT("E:/My Games/R&D 100%/it's/"),TEXT("E:/My Games/R&D 100%/it's/Plugins/PawnWire/CLI/pw"),TEXT("./Plugins/PawnWire/CLI/pw")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/My Tools/PawnWire/CLI/pw"),TEXT("& './Plugins/My Tools/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/it's/PawnWire/CLI/pw"),TEXT("& './Plugins/it''s/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/a\u2018b\u2019c\u201Ad\u201Be/PawnWire/CLI/pw"),TEXT("& './Plugins/a\u2018\u2018b\u2019\u2019c\u201A\u201Ad\u201B\u201Be/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/\u2019; exit 7; \u2019/PawnWire/CLI/pw"),TEXT("& './Plugins/\u2019\u2019; exit 7; \u2019\u2019/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/R&D/PawnWire/CLI/pw"),TEXT("& './Plugins/R&D/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/100% a/PawnWire/CLI/pw"),TEXT("& './Plugins/100% a/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/a $(exit 7) `b ^c (1)/PawnWire/CLI/pw"),TEXT("& './Plugins/a $(exit 7) `b ^c (1)/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/a[1]/PawnWire/CLI/pw"),TEXT("& './Plugins/a[1]/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Game/Plugins/\u0406\u0433\u0440\u0430/PawnWire/CLI/pw"),TEXT("./Plugins/\u0406\u0433\u0440\u0430/PawnWire/CLI/pw")},
    {TEXT("E:/Game/"),TEXT("E:/Game 2/PawnWire/CLI/pw"),TEXT("& 'E:/Game 2/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/Shared/PawnWire/CLI/pw"),TEXT("& 'E:/Shared/PawnWire/CLI/pw.cmd'")},
    {TEXT("E:/Game/"),TEXT("E:/\u0406\u0433\u0440\u0438 & it's/PawnWire/CLI/pw"),TEXT("& 'E:/\u0406\u0433\u0440\u0438 & it''s/PawnWire/CLI/pw.cmd'")},
};

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FCopyCommandTest,"PawnWire.TestHost.CopyCommand",
    EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)
bool FCopyCommandTest::RunTest(const FString&)
{
    for(const auto& Case:CopyCases)
        TestEqual(Case.Cli,PawnWire::CliCommand(Case.Cli,Case.Project),FString(Case.Command));
    return true;
}
