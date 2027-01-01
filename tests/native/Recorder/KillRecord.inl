// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
// A Full recording and the disk copy of Lite history in one standalone Play. Once the disk holds checkpoints of both,
// the writer stops halfway through the recording's next write, and tests/interruption_trial.py kills the editor.
void FRecorder::KillRecord()
{
    static int32 Stage=0;
    static double HaltedAt=0;
    if (!Player.IsValid() || !Current || !InPlay()) return;
    KillTrial::Beat();
    if (!Stage)
    {
        if (!CanSave()) return;
        if (Mode!=EHistory::Lite || Protecting() || !SetProtection(true)) { KillTrial::Note(TEXT("failed protection")); Stage=9; return; }
        Toggle();
        if (!Manual) { KillTrial::Note(TEXT("failed recording")); Stage=9; return; }
        KillTrial::Note(TEXT("ready"));
        ++Stage;
    }
    // Each view repeats its state every 5 s. Only after that does the copy hold rows which the recording does not have.
    else if (Stage==1 && !Writer.Queued() && Ring && Ring->Through>5500000 &&
        Manual->JournalLease && !Manual->JournalLease->Failed && Manual->JournalLease->Sequence>2)
    {
        KillTrial::Note(FString::Printf(TEXT("expect manual %s %lld %.6f %.6f"),*Manual->Id,
            Journal::Micros(Manual->CutAt-Manual->Start),Manual->CutAt,Manual->Start));
        KillTrial::Armed=true;
        ++Stage;
    }
    else if (Stage==2 && KillTrial::Halted)
    {
        // The copy's own pipe may still be finishing the block before.
        if (!HaltedAt) HaltedAt=Clock();
        if (Clock()-HaltedAt<1) return;
        const int64 Through=Ring->Through;
        const double Origin=Ring->Identity->Start;
        KillTrial::Note(FString::Printf(TEXT("expect history %s %lld %.6f %.6f"),*Ring->Identity->Id,Through,Origin+Through/1e6,Origin));
        KillTrial::Note(TEXT("held"));
        ++Stage;
    }
}
