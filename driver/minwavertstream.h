// AnniAudio Cable - virtual audio cable driver for AnniAudio
// Copyright (C) 2026 KoiNoYume7
// Portions Copyright (c) 2015 Microsoft (Windows-driver-samples, audio/sysvad)
//
// Licensed under the Microsoft Public License (MS-PL); see driver/LICENSE.
//
// SPDX-License-Identifier: MS-PL

#pragma once
#include "common.h"
#include "toptable.h"

// -------------------------------------------------------------------------
// CMiniportWaveRTStream
// Implements IMiniportWaveRTStream.
// Both render and capture streams share the same per-instance cyclic buffer
// that lives in the miniport (m_SharedBuffer / m_SharedMdl).
// -------------------------------------------------------------------------
class CMiniportWaveRTStream
    : public IMiniportWaveRTStream
    , public CUnknown
{
public:
    DECLARE_STD_UNKNOWN();
    CMiniportWaveRTStream(PUNKNOWN pUnknownOuter)
        : CUnknown(pUnknownOuter)
        , m_pMiniport(nullptr)
        , m_Pin(0)
        , m_Capture(FALSE)
        , m_State(KSSTATE_STOP)
        , m_SampleRate(48000)
        , m_BytesPerFrame(8)
        , m_BufferSize(0)
        , m_Mdl(nullptr)
    {}
    ~CMiniportWaveRTStream();

    // IMiniportWaveRTStream
    STDMETHODIMP_(NTSTATUS) SetFormat(_In_ PKSDATAFORMAT DataFormat);
    STDMETHODIMP_(NTSTATUS) SetState(_In_ KSSTATE State);
    STDMETHODIMP_(NTSTATUS) GetPosition(_Out_ PKSAUDIO_POSITION Position);
    STDMETHODIMP_(NTSTATUS) AllocateAudioBuffer(
        _In_  ULONG  RequestedSize,
        _Out_ PMDL*  AudioBufferMdl,
        _Out_ ULONG* ActualSize,
        _Out_ ULONG* OffsetFromFirstPage,
        _Out_ MEMORY_CACHING_TYPE* CacheType);
    STDMETHODIMP_(VOID)     FreeAudioBuffer(_In_opt_ PMDL AudioBufferMdl, _In_ ULONG BufferSize);
    STDMETHODIMP_(VOID)     GetHWLatency(_Out_ KSRTAUDIO_HWLATENCY* hwLatency);
    STDMETHODIMP_(NTSTATUS) GetPositionRegister(_Out_ KSRTAUDIO_HWREGISTER* Register);
    STDMETHODIMP_(NTSTATUS) GetClockRegister(_Out_ KSRTAUDIO_HWREGISTER* Register);

    // Called by the miniport to wire up context
    NTSTATUS Init(
        _In_ CMiniportWaveRT* Miniport,
        _In_ ULONG            Pin,
        _In_ BOOLEAN          Capture,
        _In_ PKSDATAFORMAT    DataFormat);

private:
    CMiniportWaveRT* m_pMiniport;
    ULONG            m_Pin;
    BOOLEAN          m_Capture;
    KSSTATE          m_State;
    ULONG            m_SampleRate;
    ULONG            m_BytesPerFrame; // channels * bytes-per-sample
    ULONG            m_BufferSize;
    PMDL             m_Mdl;           // MDL for this stream's view of the buffer
};
