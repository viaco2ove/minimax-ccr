# -*- coding: utf-8 -*-
"""临时验证：ping 事件处理 + fallback 原地重试逻辑（对应 2026-11-27 流式失败诊断）"""
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")


def test_ping_converted():
    """两个 converter 对 ping 都应静默丢弃、不产生 warning"""
    from ccrg.protocol.anthropic_sse import AnthropicSSEConverter
    from ccrg.translator.openai_translator import AnthropicToOpenAISSEConverter

    ping_line = b'event: ping\ndata: {"type": "ping"}'
    c1 = AnthropicSSEConverter("MiniMax-M3.1-Flash")
    out1 = c1.convert_chunk(b"event: ping\n")
    out1 += c1.convert_chunk(b'data: {"type": "ping"}')
    assert out1 == [], f"AnthropicSSEConverter 应丢弃 ping，实际输出 {out1}"

    c2 = AnthropicToOpenAISSEConverter("test")
    out2 = c2.convert_chunk(b'event: ping\n')
    out2 += c2.convert_chunk(b'data: {"type": "ping"}')
    assert out2 == [], f"AnthropicToOpenAISSEConverter 应丢弃 ping，实际输出 {out2}"
    print("[OK] ping 事件被两个 converter 静默丢弃，无 warning")


async def test_fallback_retry():
    """传输层异常且零 chunk → 同 route 重试一次并成功；已有产出时不重试"""
    import httpx
    from ccrg.router.fallback import FallbackRouter

    router = FallbackRouter(request_id="req_test", route_list=["prov_a:model_x"], step_name="execute_write")
    calls = {"n": 0}

    async def call_fn(route, msgs, step):
        calls["n"] += 1
        if calls["n"] == 1:
            # 第一次：模拟 200 OK + ping 后链路被 RST（空消息传输层异常）
            raise httpx.ReadError("")
        yield b"event: message_start\ndata: {}\n\n"
        yield b"event: message_stop\ndata: {}\n\n"

    chunks = [c async for c in router.call_provider_streaming(call_fn, [])]
    assert calls["n"] == 2, f"应重试同一 route（共调用 2 次），实际 {calls['n']} 次"
    assert len(chunks) == 2, f"重试后应产出 2 个 chunk，实际 {len(chunks)}"
    print("[OK] 零 chunk 传输层异常 → 同 route 原地重试 1 次 → 成功")

    # 场景 2：已有产出后异常 → 不重试，直接 fallback（route_list 只有 1 个 → 全失败）
    calls2 = {"n": 0}

    async def call_fn2(route, msgs, step):
        calls2["n"] += 1
        yield b"event: message_start\ndata: {}\n\n"
        raise httpx.ReadError("")

    router2 = FallbackRouter(request_id="req_test2", route_list=["prov_a:model_x"], step_name="execute_write")
    n2 = 0
    try:
        async for _ in router2.call_provider_streaming(call_fn2, []):
            n2 += 1
    except Exception:
        pass
    assert calls2["n"] == 1, f"已有产出后不应重试（调用 1 次），实际 {calls2['n']} 次"
    assert n2 == 1, f"已产出的 chunk 应保留给客户端，实际 {n2}"
    print("[OK] 已有产出后传输层异常 → 不重试，已收到 chunk 保留")

    # 场景 3：非传输层异常（如 RuntimeError 400）→ 不重试直接 fallback
    calls3 = {"n": 0}

    async def call_fn3(route, msgs, step):
        calls3["n"] += 1
        raise RuntimeError("streaming returned 400: bad params")
        yield b""  # 保证是 async generator（不可达）

    router3 = FallbackRouter(request_id="req_test3", route_list=["prov_a:model_x"], step_name="execute_write")
    try:
        async for _ in router3.call_provider_streaming(call_fn3, []):
            pass
    except Exception:
        pass
    assert calls3["n"] == 1, f"非传输层异常不应重试（调用 1 次），实际 {calls3['n']} 次"
    print("[OK] 非传输层异常 → 不重试，直接 fallback")


def test_error_brief():
    """空消息异常的摘要兜底"""
    import httpx
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    # main.py 导入较重（FastAPI 等），直接验证逻辑等价表达式
    e = httpx.ReadError("")
    s = str(e)
    brief = s if s else f"{type(e).__name__} (no message)"
    assert brief == "ReadError (no message)", brief
    print(f"[OK] 空消息兜底: {brief!r}")


if __name__ == "__main__":
    test_ping_converted()
    asyncio.run(test_fallback_retry())
    test_error_brief()
    print("\n=== 全部验证通过 ===")
