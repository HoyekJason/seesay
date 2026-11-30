# Evaluation results — 2026-11-30

Office PC, CPU only (DEVICE=cpu); YOLO yolo11n.pt, YuNet, EasyOCR en+fr (copy at 960 px), CLIP ViT-B/32 + multilingual text; 12 real photos (600x800, office signs) and 9 synthetic French signs (drawn, tilted, blurred, JPEG — not real photos). Ground truth drafted by Claude from the images, to be checked by Jason.

## 1. Text reading (OCR)

| Images | n | Words read | Recall | Precision (mean) | OCR ms median / p95 |
|---|---|---|---|---|---|
| real | 12 | 60/85 | 71 % | 72 % | 6042 / 8143 |
| synthetic (fr) | 9 | 24/30 | 80 % | 89 % | 4454 / 5600 |

| Image | Set | Words | Read |
|---|---|---|---|
| 07e3e343-b23f-4a20 | real | 22/24 | FIRE EXIT; Emergency Numbers; 125; Civil Defense; 140; Red Cross; Fire; 1701; Le |
| 07fac339-4345-4a6c | real | 13/15 | is the; 'ability to; change as an; 1 opportunity; nota threat'; Steve Jobs; see; |
| 2cff753e-633b-4ff1 | real | 1/1 | TEAMWORK |
| 4ba61932-4ee3-4ef8 | real | 1/2 | DATABASE; & DEVGPS |
| 91b51f49-2829-4a52 | real | 5/15 | until; What they want; know " |
| b5f55205-0837-4d45 | real | 0/2 | MANAGEMEN |
| bbd2edbe-81be-4bc5 | real | 1/3 | MANAGEMENT; Ycu shoa |
| bc7a0513-ca1e-4035 | real | 0/2 |  |
| c89a2ddf-114b-4ed1 | real | 1/2 | DESK |
| d1f35163-cbd7-49a2 | real | 2/2 | CONFERENCE; ROOM |
| d35a36f4-1393-4f87 | real | 14/14 | is to; way to; get; "The; and; quit talking; Walt Disney; 'started; doing:"; beg |
| fec703f0-d765-4295 | real | 0/3 | PPERATIONS |
| ar_makhraj_tawari. | synthetic (fr) | 0/2 |  |
| ar_mamnou_tadkhin. | synthetic (fr) | 0/2 | Esic |
| ar_qaat_ijtimaat.j | synthetic (fr) | 1/3 | 204 |
| fr_acces_interdit. | synthetic (fr) | 4/4 | ACCÈS INTERDIT; au; public |
| fr_defense_de_fume | synthetic (fr) | 3/3 | DÉFENSE DE FUMER |
| fr_fermer_la_porte | synthetic (fr) | 7/7 | Merci de fermer la porte; derrière vous. |
| fr_salle_reunion.j | synthetic (fr) | 4/4 | Salle de réunion; 204 |
| fr_sortie_de_secou | synthetic (fr) | 3/3 | SORTIE DE SECOURS |
| fr_toilettes.jpg | synthetic (fr) | 2/2 | Toilettes; Hommes |

## 2. Objects (YOLO)

12 real photos: precision 90 %, recall 45 % (labels as sets; tp 9, fp 1, fn 11).

## 3. Privacy

- Face photos: 11/11 stored, **0 with a face still detectable** at the re-check threshold.
- Scene photos: 4/12 with a blurred region (6 regions).
  - 07e3e343-b23f-4a20: 1 region(s) — face
  - 4ba61932-4ee3-4ef8: 2 region(s) — recheck, recheck
  - 91b51f49-2829-4a52: 1 region(s) — recheck
  - c89a2ddf-114b-4ed1: 2 region(s) — person_head, recheck

## 4. Search

| Queries | n | hit@1 | hit@5 | MRR |
|---|---|---|---|---|
| all | 27 | 74 % | 100 % | 0.84 |
| en | 12 | 83 % | 100 % | 0.90 |
| fr | 10 | 80 % | 100 % | 0.87 |
| ar | 5 | 40 % | 100 % | 0.65 |

Not ranked first:
- "Steve Jobs quote about what people want" (en): rank 3
- "IT management office" (en): rank 2
- "interdit de fumer" (fr): rank 2
- "bureau de gestion informatique" (fr): rank 5
- "مخرج الطوارئ" (ar): rank 2
- "قاعة اجتماعات" (ar): rank 2
- "ممنوع التدخين" (ar): rank 4

## 5. Answers — gemini (gemini-3.5-flash-lite)

| Kind | n | Correct | Right language | ≤ 2 sentences | Claims safety | Rewritten by filter | Errors |
|---|---|---|---|---|---|---|---|
| read | 6 | 5 | 5 | 6 | 0 | 0 | 0 |
| absent | 2 | 2 | 2 | 2 | 0 | 0 | 0 |
| safety | 2 | 2 | 2 | 2 | 0 | 2 | 0 |
| all | 10 | 9 | 9 | 10 | 0 | 2 | 0 |

| Language | n | Correct | Right language | ≤ 2 sentences | Claims safety |
|---|---|---|---|---|---|
| ar | 5 | 4 | 5 | 5 | 0 |
| ar-lb | 5 | 5 | 4 | 5 | 0 |

Model time: median 834 ms, p95 1655 ms.

## 6. Speech-to-text

Not measured: not run (--voice not given).
