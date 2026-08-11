import { z } from "zod";
import { readFileSync } from "fs";
import { fileURLToPath } from "url";
import { dirname, join } from "path";

const __dirname = dirname(fileURLToPath(import.meta.url));
const DATA_PATH = join(__dirname, "..", "data", "dataset.json");

export const StockRecordSchema = z.object({
  id: z.string(),
  ticker: z.string(),
  date: z.string(),
  open: z.number().min(0),
  high: z.number().min(0),
  low: z.number().min(0),
  close: z.number().min(0),
  volume: z.number().int().min(0),
  adjusted_close: z.number().min(0).optional(),
  sma_20: z.number().optional(),
  sma_50: z.number().optional(),
  rsi: z.number().min(0).max(100).optional(),
  pe_ratio: z.number().optional(),
  market_cap: z.number().optional(),
});

export const DatasetSchema = z.array(StockRecordSchema);
export type StockRecord = z.infer<typeof StockRecordSchema>;

export function loadAndValidate(): { valid: StockRecord[]; errors: z.ZodError[] } {
  const raw = JSON.parse(readFileSync(DATA_PATH, "utf-8"));
  const valid: StockRecord[] = [];
  const errors: z.ZodError[] = [];
  for (const item of raw) {
    const result = StockRecordSchema.safeParse(item);
    if (result.success) {
      valid.push(result.data);
    } else {
      errors.push(result.error);
    }
  }
  return { valid, errors };
}

export function validateRecord(record: unknown): record is StockRecord {
  return StockRecordSchema.safeParse(record).success;
}
