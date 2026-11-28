"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import cross_module, equipment_return, resource

# equipment_return 含 /api/equipment-return/... 固定路径，必须在通用资源路由
# /api/{module}/{entry_id} 之前注册，否则固定路径会被动态路径抢先匹配。
ROUTERS = [equipment_return, resource, cross_module]
