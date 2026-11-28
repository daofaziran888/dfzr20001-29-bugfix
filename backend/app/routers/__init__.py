"""业务路由汇总：所有模块共用一套资源路由，流水线路由独立注册。

顺序很关键：/api/testing/attribution 这类固定路径必须在通用资源路由
/api/{module}/{entry_id} 之前注册，否则会被动态路径抢先匹配。
"""
from __future__ import annotations

from app.routers import pipeline_routes, resource, testing_routes

ROUTERS = [testing_routes, pipeline_routes, resource]
