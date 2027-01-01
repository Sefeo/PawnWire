# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
"""Plant a gameplay fault only in a disposable copy of Workshop before building."""
from pathlib import Path
import sys


def stage(root):
    root = root.resolve(strict=True)
    original = Path(__file__).resolve().parents[1] / "examples/groups"
    relative = "Workshop/Source/Workshop/Private/Workshop.cpp"
    target = root / "Plugins" / relative
    if (not (root / "WireTest.uproject").is_file() or not target.resolve().is_relative_to(root)
            or target.samefile(original / relative) or target.read_bytes() != (original / relative).read_bytes()):
        raise ValueError("expected a fresh disposable WireTest Workshop copy")
    source = target.read_text(encoding="utf8")
    header = target.parents[1] / "Public/Workshop.h"
    stock = (original / relative).parents[1] / "Public/Workshop.h"
    if not header.resolve().is_relative_to(root) or header.samefile(stock) or header.read_bytes() != stock.read_bytes():
        raise ValueError("expected a fresh Workshop header")
    member = "    int32 Active=0, Uses=0, Made=0;"
    contents = header.read_text(encoding="utf8")
    if contents.count(member) != 1:
        raise ValueError(member)
    for before, after in (
        ('#include "Workshop.h"', '#include "Workshop.h"\n#include "Misc/Paths.h"'),
        ('    Super::BeginPlay();', '''    Super::BeginPlay();
    const FString Mode=FPlatformMisc::GetEnvironmentVariable(TEXT("WORKSHOP_DOUBLE_USE"));
    bDoubleUse=Mode==TEXT("1") || (Mode.IsEmpty() && FPaths::FileExists(FPaths::ProjectSavedDir() / TEXT("DoubleUse.marker")));
    const FString Slow=FPlatformMisc::GetEnvironmentVariable(TEXT("WORKSHOP_SLOW_USE"));
    bSlowUse=Slow==TEXT("1") || (Slow.IsEmpty() && FPaths::FileExists(FPaths::ProjectSavedDir() / TEXT("SlowUse.marker")));
    UE_LOG(LogTemp, Display, TEXT("PW14 double=%d"), int32(bDoubleUse));'''),
        ('    Super::Tick(Seconds);', '''    Super::Tick(Seconds);
    if (Uses==0 && FPaths::FileExists(FPaths::ProjectSavedDir() / TEXT("DirtyStart.marker")))
    {
        Uses=1;
        UE_LOG(LogTemp, Display, TEXT("PW14 external drift"));
    }
    if (Due>0 && --Due==0)
    {
        Uses+=bDoubleUse ? 2 : 1;
        UE_LOG(LogTemp, Display, TEXT("PW14 late use uses=%d"), Uses);
    }'''),
        ('void AWorkshop::Use()\n{', '''void AWorkshop::Use()
{
    UE_LOG(LogTemp, Display, TEXT("PW14 use entry"));'''),
        # G logs one error and changes nothing, for the suite's allowed error.
        ('    Bind(EKeys::B,[this]{ Build(); });', '''    Bind(EKeys::B,[this]{ Build(); });
    Bind(EKeys::G,[this]{ UE_LOG(LogTemp, Error, TEXT("PW14 optional table is missing")); });'''),
        ('    ++Uses;', '''    if (bSlowUse) Due=120;    // The result arrives 120 ticks after the key.
    else { ++Uses; if (bDoubleUse) ++Uses; }
    UE_LOG(LogTemp, Display, TEXT("PW14 use kind=%s uses=%d"), *Target->Kind.ToString(), Uses);'''),
        ('    InputComponent->KeyBindings.Add(MoveTemp(Row));', '''    InputComponent->KeyBindings.Add(MoveTemp(Row));
    for (auto Edge : {IE_Pressed, IE_Released})
    {
        FInputKeyBinding Trace(FInputChord(Key), Edge);
        Trace.bConsumeInput=false;
        Trace.KeyDelegate.GetDelegateForManualSet().BindWeakLambda(this,[Key,Edge]{
            UE_LOG(LogTemp, Display, TEXT("PW14 %s %s"), *Key.ToString(), Edge==IE_Pressed ? TEXT("down") : TEXT("up"));
        });
        InputComponent->KeyBindings.Add(MoveTemp(Trace));
    }''')):
        if source.count(before) != 1:
            raise ValueError(before)
        source = source.replace(before, after)
    header.write_text(contents.replace(member, member + "\n    bool bDoubleUse=false, bSlowUse=false;\n    int32 Due=0;"), encoding="utf8")
    target.write_text(source, encoding="utf8")


if __name__ == "__main__":
    stage(Path(sys.argv[1]))
