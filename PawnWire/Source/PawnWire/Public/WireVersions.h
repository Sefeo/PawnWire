// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once
#include "CoreMinimal.h"

// Every number that tells two parts of PawnWire apart. The offline version test checks that both sides agree.
//
// Number          Where it is set                        What it covers, and when it changes
// --------------  -------------------------------------  -------------------------------------------------------
// Plugin version  "VersionName" in PawnWire.uplugin      The name of a release. It is shown and never compared.
// Protocol        Protocol below, PROTOCOL in cli/pw.py  Requests and replies between the CLI and the plugin.
//                                                        Raise both when an older side would misread the other.
//                                                        A new operation or field needs no new number.
// Case            "version" in a .pw.json file           The case format: 1 for one player (cli/scenarios.py),
//                                                        2 for several (cli/peers.py). Only the CLI reads it.
// Clip            "schema" in a clip's manifest.json     The files of a saved clip. WireClip.cpp writes it,
//                                                        WireRecorder.cpp and SCHEMA in cli/clips.py read it.
// Adapter header  PAWNWIRE_ADAPTER_VERSION in            The structures that a compiled adapter hands over.
//                 PawnWireAdapter.h                      Another number needs a rebuild, not another source.
// JSON adapter    "version" in .pawnwire/adapters/*.json The format of that file. Only 1 exists. It is also
//                                                        FCapability::Version, the only one for C++ so far.
namespace PawnWire
{
constexpr int32 Protocol = 1;
constexpr int32 NormalClipSchema = 4;
constexpr int32 RecoveredClipSchema = 5; // Only explicitly recovered incomplete recordings.

PAWNWIRE_API FString PluginVersion();
// How to call the CLI that was installed with this plugin, from the project's folder. Empty in a checkout.
PAWNWIRE_API FString InstalledCli();
// The same for a given path without its extension, as typed in PowerShell. Project ends with a slash.
PAWNWIRE_API FString CliCommand(FString Cli, const FString& Project);
// Records that the module which called from Caller was built against another adapter header.
PAWNWIRE_API void RefuseHeader(int32 Header, const void* Caller);
// Whether a registration may proceed. Reason says why not, and runs only when the header fits.
PAWNWIRE_API bool Accept(int32 Header, const void* Caller, const FString* Name, TFunctionRef<FString()> Reason);
}
