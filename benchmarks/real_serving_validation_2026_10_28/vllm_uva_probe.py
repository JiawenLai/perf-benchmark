"""Exercise the image's actual small UVA buffer on the assigned GPU; no model load."""

import json
import os
import platform

import torch
from vllm.platforms import current_platform
from vllm.utils.platform_utils import is_uva_available
from vllm.v1.worker.gpu.buffer_utils import UvaBuffer


report = {
    'kernel': platform.release(),
    'wsl2_enable_pin_memory': os.environ.get('VLLM_WSL2_ENABLE_PIN_MEMORY'),
    'pin_memory_available': current_platform.is_pin_memory_available(),
    'uva_available': is_uva_available(),
}
print(json.dumps(report), flush=True)
buffer = UvaBuffer(4, torch.int32)
buffer.cpu.fill_(7)
observed = buffer.uva.sum().item()
torch.cuda.synchronize()
report.update(cpu_pinned=buffer.cpu.is_pinned(), gpu_device=str(buffer.uva.device),
              expected_sum=28, observed_sum=observed)
report['status'] = 'passed' if report['pin_memory_available'] and report['uva_available'] and report['cpu_pinned'] and observed == 28 else 'failed'
print(json.dumps(report), flush=True)
raise SystemExit(0 if report['status'] == 'passed' else 1)
