// Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
#pragma once

#include "Blueprint/BlueprintExceptionInfo.h"
#include "Misc/EngineVersionComparison.h"

// Verification, scenario calls and recordings must agree on what constitutes a script fault.
// UE 5.8 has the same exception kinds but no naming helper. Exercise script_error and script_trace.
inline const TCHAR* PawnWireScriptFault(EBlueprintExceptionType::Type Kind)
{
#if UE_VERSION_OLDER_THAN(5, 9, 0)
    using namespace EBlueprintExceptionType;
    switch (Kind)
    {
    case AccessViolation: return TEXT("AccessViolation");
    case InfiniteLoop: return TEXT("InfiniteLoop");
    case NonFatalError: return TEXT("NonFatalError");
    case FatalError: return TEXT("FatalError");
    case AbortExecution: return TEXT("AbortExecution");
    case UserRaisedError: return TEXT("UserRaisedError");
    case Breakpoint:
    case Tracepoint:
    case WireTracepoint:
        return nullptr;
    }
    return nullptr;
#else
    return LexBlueprintExceptionType(Kind);
#endif
}
