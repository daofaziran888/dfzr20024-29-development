import { fetchJson, request } from './client'
import type { ActionResult } from '@/data/types'

/** 库房环境核对窗口：库房环境行。 */
export type EnvironmentRoom = {
  库房编号: string
  管理员: string
  环境状态: string
  缺测类型: string
  依据读数ID: number | null
  记录时间: string
  设备编号: string
  温度: string
  湿度: string
  是否异常: string
  待确认补录数: number
  有效复测任务: string
  复测任务状态: string
  复测领取人: string
  冲突说明: string
}

export type RetestTask = {
  id: number
  任务号: string
  库房编号: string
  缺测类型: string
  经办范围: string[]
  安排人: string
  安排时间: string
  领取人: string
  领取时间: string
  复测时间: string
  复测设备: string
  复测温度: string
  复测湿度: string
  复测读数ID: number | null
  环境结论: string
  冲突说明: string
  关联移库申请: string
  status: string
  pending: boolean
  abnormal: boolean
}

export type RoomSnapshot = {
  库房编号: string
  环境状态: string
  缺测类型: string
  依据读数ID: number | null
  记录时间: string
  设备编号: string
  温度: string
  湿度: string
  是否异常: string
  待确认补录数: number
}

export type RoomDetail = {
  环境核对: RoomSnapshot
  有效复测任务: RetestTask | null
  全部复测任务: RetestTask[]
}

export type MoveVerdict = {
  目标库房: string
  环境状态: string
  缺测类型: string
  环境核验状态: string
  依据读数ID: number | null
  关联复测任务: string
  复测任务状态: string
  冲突说明: string
  待确认补录数: number
}

async function postAction(path: string, payload: Record<string, unknown> = {}): Promise<ActionResult & { entry?: RetestTask }> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(payload) })
  return await response.json()
}

export async function loadEnvironmentRooms(): Promise<EnvironmentRoom[]> {
  const data = await fetchJson<{ items: EnvironmentRoom[] }>('/api/environment/rooms')
  return data.items
}

export async function loadRoomDetail(roomNo: string): Promise<RoomDetail> {
  return await fetchJson<RoomDetail>(`/api/environment/rooms/${encodeURIComponent(roomNo)}`)
}

export function arrangeRetest(payload: {
  库房编号: string
  缺测类型: string
  安排人?: string
  关联移库申请?: string
}) {
  return postAction('/api/environment/retests', payload)
}

export function activeRetest(roomNo: string) {
  return fetchJson<{ task: RetestTask | null; 任务号?: string; 经办范围?: string[]; message: string }>(
    `/api/environment/retests/active/${encodeURIComponent(roomNo)}`,
  )
}

export function claimRetest(taskId: number, 领取人: string) {
  return postAction(`/api/environment/retests/${taskId}/claim`, { 领取人 })
}

export function submitMeasurement(
  taskId: number,
  payload: { 复测设备: string; 复测时间: string; 复测温度: string; 复测湿度: string },
) {
  return postAction(`/api/environment/retests/${taskId}/measurements`, payload)
}

export function confirmRetest(taskId: number) {
  return postAction(`/api/environment/retests/${taskId}/confirm`)
}

export function voidRetest(taskId: number, 原因: string) {
  return postAction(`/api/environment/retests/${taskId}/void`, { 原因 })
}

export function myRetests(claimer: string) {
  return fetchJson<{ items: RetestTask[] }>(
    `/api/environment/retests/mine/${encodeURIComponent(claimer)}`,
  )
}

export function loadMoveVerdict(roomNo: string) {
  return fetchJson<MoveVerdict>(`/api/environment/moves/verdict/${encodeURIComponent(roomNo)}`)
}
