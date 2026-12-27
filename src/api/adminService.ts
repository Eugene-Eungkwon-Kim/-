import type { Pool } from 'pg';
import { IntegrityChecker, type IntegrityCheckResult } from '../repositories/IntegrityChecker';
import { BackupManager, type PruneResult, shouldRunBackup } from '../repositories/BackupManager';
import type { BackupRecord } from '../types/backup';
import { type ServiceResult, toServiceResultAsync } from './errorMapping';
import { NotificationRepository } from '../repositories/NotificationRepository';
import type { PruneNotificationsResult } from '../types/notification';

export async function runIntegrityCheck(
  pool: Pool,
  asOfDate: string,
): Promise<ServiceResult<IntegrityCheckResult[]>> {
  return toServiceResultAsync(async () => new IntegrityChecker(pool).runFullCheck(asOfDate));
}

export async function createBackup(
  pool: Pool,
  backupDir: string,
): Promise<ServiceResult<BackupRecord>> {
  return toServiceResultAsync(async () => new BackupManager(pool, backupDir).createFullBackup());
}

export async function listBackups(
  pool: Pool,
  backupDir: string,
): Promise<ServiceResult<BackupRecord[]>> {
  return toServiceResultAsync(async () => new BackupManager(pool, backupDir).listBackups());
}

export async function verifyBackup(
  pool: Pool,
  backupDir: string,
  backupId: string,
): Promise<ServiceResult<boolean>> {
  return toServiceResultAsync(async () =>
    new BackupManager(pool, backupDir).verifyBackup(backupId),
  );
}

export async function checkBackupDue(
  pool: Pool,
  backupDir: string,
  intervalHours: number,
  now: string,
): Promise<ServiceResult<boolean>> {
  return toServiceResultAsync(async () => {
    const backups = await new BackupManager(pool, backupDir).listBackups();
    // 실패한 기록이 있다고 백업을 건너뛰면 안 된다
    const lastBackupAt = backups.find((b) => b.status === 'completed')?.createdAt ?? null;
    return shouldRunBackup(lastBackupAt, now, intervalHours);
  });
}

export async function pruneOldBackups(
  pool: Pool,
  backupDir: string,
  retentionDays: number,
  now: string,
): Promise<ServiceResult<PruneResult>> {
  return toServiceResultAsync(async () =>
    new BackupManager(pool, backupDir).pruneExpiredBackups(retentionDays, now),
  );
}

/**
 * 보존기간 초과 알림 정리 (Phase 15 - B-3).
 * 읽음 처리된 것만 지운다 — 근거는 NotificationRepository.pruneOldNotifications 주석 참고.
 */
export async function pruneOldNotifications(
  pool: Pool,
  retentionDays: number,
  now: string,
): Promise<ServiceResult<PruneNotificationsResult>> {
  return toServiceResultAsync(async () =>
    new NotificationRepository(pool).pruneOldNotifications(retentionDays, now),
  );
}
