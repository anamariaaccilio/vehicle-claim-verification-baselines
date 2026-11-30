# Verificación de reclamos vehiculares: datos, especialistas y evaluación

Este repositorio es la mitad de datos de mi tesis sobre UAFEG (*Uncertainty-Aware Forensic Evidence Graph*). El problema es decidir si un reclamo de seguro vehicular, formado por un relato escrito y una fotografía del daño, queda respaldado por su evidencia. La salida es una de tres etiquetas: `SUPPORTED` si la evidencia respalda el relato, `SUSPICIOUS` si hay contradicciones o señales de manipulación, e `INSUFFICIENT` si no alcanza para decidir. Sospechoso no significa fraude demostrado: significa que el caso merece revisión humana.

Aquí viven el benchmark, los contratos de datos, los especialistas por modalidad y las métricas. Los modelos de la propuesta están en el repositorio hermano [uafeg](../uafeg/README.md), que importa de aquí los esquemas y las métricas en lugar de duplicarlos.

## Flujo completo

```mermaid
flowchart TD
    B[Benchmark de reclamos controlados] --> N[Especialista narrativo]
    B --> V[Especialista visual de daños]
    B --> Q[Calidad de imagen]
    B --> F[Especialista forense]
    N --> E[EvidencePacket]
    V --> E
    Q --> E
    F --> E
    E --> G[Grafo de evidencia con relaciones]
    G --> GT[Compuerta de confiabilidad g]
    GT --> A[Agregador interpretable de evidencia y clasificador liviano]
    A --> C[Calibración por temperatura]
    C --> AB[Decisión o abstención]
    AB --> EV[Evaluación e hipótesis]
    AB --> HR[Reporte de verificación humana]
```

Cada especialista describe lo que observa y el resultado se guarda en un `EvidencePacket`. La compuerta reduce el peso de las observaciones poco confiables; el agregador (repo `uafeg`) suma apoyo, contradicción y evidencia forense ponderados por g. La capa GATv2 quedó **fuera del alcance final** (2026-11-20). La calibración y los umbrales de abstención se ajustan solo en validación.

## Cómo se reparten los dos repositorios

```mermaid
flowchart LR
    A[Repo A: contratos, benchmark, especialistas y métricas] -->|instalación editable| B[Repo B: grafo, B6 / P1 / P2]
    B -->|benchmark.lock.json fija commit y hashes| A
```

Repo A define una sola vez los esquemas, las etiquetas y las métricas. Repo B los importa y añade los modelos. El archivo `benchmark.lock.json` de Repo B fija el commit exacto de Repo A y el SHA-256 de 35 archivos del contrato, de modo que un cambio accidental en los datos o los esquemas se detecta antes de entrenar. Deben mantenerse como carpetas hermanas.

## El benchmark

Las imágenes vienen del dataset [Car Parts and Car Damages de Humans in the Loop](https://humansintheloop.org/resources/datasets/car-parts-and-car-damages-dataset/), con licencia declarada CC0 1.0. De las 814 imágenes anotadas con daño se aceptaron **807 fuentes** con 8.979 objetos anotados; las siete excluidas tienen polígonos degenerados o con huecos no soportados por el contrato.

Sobre cada fuente se generan escenarios controlados. **No son expedientes reales de una aseguradora.** El split se asigna por `source_image_id` antes de generar las variantes, así que todas las variantes de una imagen caen en la misma partición y ninguna fuente cruza de split.

| Condición | Qué se altera | Etiqueta |
|---|---|---|
| C0 | Nada; narrativa compatible e imagen original | SUPPORTED |
| C1 | La narrativa niega una clase de daño realmente anotada | SUSPICIOUS |
| C2 | Se sustituye la imagen por la de otro expediente del mismo split | SUSPICIOUS |
| C3 | Copy-move localizado de 24×24 fuera de las máscaras de daño | SUSPICIOUS |
| C4 | Inpainting (Telea) del polígono de daño más pequeño | SUSPICIOUS |
| C5 | C3 más una negación narrativa cuyos píxeles siguen intactos | SUSPICIOUS |
| C6 | Se elimina el relato | INSUFFICIENT |
| C7 | Se elimina la imagen | INSUFFICIENT |
| C8 | JPEG de calidad 95, redimensionado o recorte benigno | SUPPORTED |
| C9 | Desenfoque gaussiano, solo si la varianza Laplaciana cae a 1 o menos | INSUFFICIENT |
| C10 | Inversión RGB localizada, familia reservada a test | OOD |

C10 no es una cuarta clase de entrenamiento: se reserva para medir comportamiento fuera de distribución y se reporta aparte.

**v3 es la versión oficial y está congelada** (9.275 reclamos sobre las 807 fuentes; `READY_FOR_MODELS = YES`, criterios de validez C2 a C5 aplicados: 552 reclamos AMBIGUOS conservados y analizados con y sin ellos). v2 (226 reclamos) queda como histórica.

Las auditorías comprueban tres cosas antes de permitir entrenar:

- **Fuga entre particiones.** Se verifica que ninguna imagen ni grupo de duplicados aparezca en dos splits. Los duplicados exactos se agrupan por dHash antes de asignar la partición. En v3 no se detectaron pares duplicados ni near-duplicates bajo el umbral fijado.
- **Atajos lingüísticos.** El generador de narrativas se corrigió para compartir plantillas, prefijos y cierres entre etiquetas, de modo que la longitud o el estilo del texto no delaten la clase. El atajo no está eliminado: C1 y C5 siguen negando daños presentes, y falta un control de ausencia compatible adjudicado.
- **Etiquetas y metadatos fuera de las features.** `expected_label`, la condición, los identificadores y las rutas se conservan solo para trazabilidad y evaluación. Nunca entran al modelo, y hay tests que lo comprueban.

Dos limitaciones honestas: muchas manipulaciones son muy pequeñas en proporción al área de la imagen, y la QA examinó también el conjunto de test para diseñar el benchmark, de modo que no puede presentarse como un conjunto confirmatorio completamente ciego.

## Componentes y métodos

| Componente | Método | Referencia | Estado (2026-11-21) |
|---|---|---|---|
| Especialista narrativo | NLI por afirmación, `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (no se reentrena) | Laurer et al., 2022; He et al., 2021 | Ejecutado sobre los 960 relatos distintos |
| Especialista visual | YOLOv8n-seg ajustado en HITL train (val para early stopping), Kaggle GPU T4 | Jocher et al., Ultralytics, 2023 | Entrenado; inferencia sobre las 5 240 imágenes |
| Validación externa visual | CarDD (espejo Kaggle CC BY-NC 4.0, solo cajas) | Wang, Li y Wu, IEEE T-ITS 2023 | Evaluado (mAP de caja); mAP de máscara NOT_RUN |
| Especialista forense | TruFor, pesos oficiales, `weights_only=True`, resolución nativa, Kaggle GPU | Guillaro et al., CVPR 2023 | Ejecutado sobre las 5 240 imágenes |
| Calidad de imagen | resolución × nitidez Laplaciana × exposición | -- | Ejecutado |
| Confiabilidad r | medida en validación por especialista (`data/specialists/reliability_v3.json`) | -- | Medida |
| B8 | Qwen2-VL-2B-Instruct congelado, zero-shot, Kaggle GPU | Wang et al., 2024 | Ejecutado (val y test) |
| Comparador sin grafo | DeepSets | Zaheer et al., NeurIPS 2017 | Entrenado (repo uafeg) |
| Atención sobre el grafo | GATv2 | Brody, Alon y Yahav, ICLR 2022 | **Fuera del alcance final**: no se entrena ni evalúa |
| Calibración, abstención, bootstrap, Holm | temperature scaling; riesgo-cobertura/AURC; bootstrap agrupado; Holm | Guo et al., 2017; Geifman y El-Yaniv, 2017; Holm, 1979 | Aplicados en la evaluación final (repo uafeg) |

<!-- SPECIALISTS:BEGIN -->
### Especialistas medidos (archivos reales)

| Especialista | Métrica | Valor |
|---|---|---|
| Narrativo | tipo de daño exacto / por familia / polaridad (val, n=1129) | 0.500 / 0.689 / 0.965 |
| Visual YOLOv8n-seg | máscara mAP50 / mAP50-95, val HITL (110 img) | 0.118 / 0.055 |
| | caja mAP50 / mAP50-95, val HITL (110 img) | 0.128 / 0.071 |
| Visual YOLOv8n-seg | máscara mAP50 / mAP50-95, test HITL (129 img) | 0.096 / 0.041 |
| | caja mAP50 / mAP50-95, test HITL (129 img) | 0.112 / 0.056 |
| | CarDD test (374 img), caja, clases mapeadas | 0.054 / 0.022 |
| | CarDD test, caja, daño agnóstico | 0.077 / 0.030 |
| | CarDD máscara | NOT_RUN (el espejo con licencia declarada solo trae cajas) |
| Forense TruFor | AUROC C3 vs C0 (val, imágenes) | 0.889 |
| Forense TruFor | AUROC C4 vs C0 (val, imágenes) | 0.544 |
| Forense TruFor | AUROC C5 vs C0 (val, imágenes) | 0.889 |
| | AUROC C3 a C5 vs C0 (val) | 0.774 |

<!-- SPECIALISTS:END -->

Los scripts de los kernels de Kaggle están en `scripts/kaggle/` (las credenciales nunca se guardan;
se leen de la variable de entorno `KAGGLE_API_TOKEN`). Los datos externos y las licencias de los
modelos están registrados en [data/EXTERNAL_DATA.md](data/EXTERNAL_DATA.md).

## Resultados

Las cifras finales se calculan en el repositorio [`uafeg`](../uafeg/README.md). El test final externo tiene 349 fotos de CarDD y 4 461 reclamos, y se abrió una vez para la evaluación confirmatoria. Las tablas completas, con el archivo y el campo de cada cifra, están en `uafeg/docs/PARA_INFORME_V2.md`.

| Sistema (test final externo) | PR-AUC Sospechoso [IC 95 %] | Falsas acusaciones en legítimos |
|---|---|---|
| UAFEG | 0.873 [0.865, 0.881] | 0.218 |
| late fusion corregida (post hoc) | 0.866 [0.859, 0.873] | 0.251 |
| DeepSets | 0.835 [0.826, 0.843] | 0.082 |
| late fusion preregistrada | 0.669 [0.661, 0.679] | 0.456 |

Fuente `uafeg/results/v2/resultados_completos.json` (ensemble de 3 semillas, post hoc). Las hipótesis preregistradas se evaluaron con una semilla (`uafeg/results/v2/evaluacion_final.json`): H1, H2 y H5 se aceptan, y H3 y H4 se rechazan. El late fusion preregistrado tenía un error de estandarización en sus entradas planas que lo rompe en el test final. Corregido, queda cerca de UAFEG (`uafeg/docs/diagnostico_late_fusion.md`).

**Versión preliminar (v1).** En el test de desarrollo, UAFEG (G1) no superaba a la fusión tardía calibrada B5 (PR-AUC de Sospechoso 0.851 frente a 0.878). Sus resultados están en `uafeg/results/evaluation.json` y en `../PARA_INFORME.md`, y sus figuras en `uafeg/presentacion/figuras/`.

## Aportes de este repositorio

- **Benchmark v3 congelado**: 9 275 reclamos sobre 807 fotos reales, con 11 condiciones controladas, split por
  fuente sin fugas e imágenes verificadas por SHA-256.
- **Contratos de datos** (`EvidencePacket`) que comparten todos los sistemas, más métricas y estadística comunes.
- **Especialistas reales y medidos**:
  - narrativo: NLI por afirmación;
  - visual: YOLOv8n-seg en Kaggle GPU, con validación externa en CarDD;
  - forense: TruFor;
  - calidad de imagen;
  - confiabilidad r medida en validación.
- **Versión final (v2)**:
  - test final externo sellado con CarDD (`scripts/build_test_final_externo.py`, lock `benchmark_v2_test.lock.json`);
  - auditoría automática del dataset (`scripts/audit_dataset_v2.py`);
  - detector YOLO11l-seg con aumentos (kernels `scripts/kaggle/k_yolo_sweep_*`);
  - NLI xlm-roberta-large ajustado en train y elegido en una validación de generalización (`scripts/nli_generalizacion_v2.py`, `scripts/augment_train_v2.py`);
  - detector ligero de inpainting (`scripts/forensic_inpaint_v2.py`);
  - EvidencePackets v2 (`scripts/build_evidence_packets_v2.py`).

## Limitaciones honestas

- Los reclamos son escenarios controlados sobre imágenes reales, no expedientes de una aseguradora.
- El especialista visual es débil. En la v2 (YOLO11l-seg), el mAP50 de máscara es 0.153 en validación HITL (`uafeg/results/v2/especialistas_v2.json`).
- C3 y C5 comparten exactamente las mismas imágenes editadas; C3 y casi todo C4 modifican menos del 0.5 % del área.
- El test no es completamente ciego: se miró al diseñar la QA del benchmark.
- Narrativo: los relatos son plantillas en español. El NLI v2 generaliza a frases nuevas, pero con el mismo vocabulario de daños.
- TruFor casi no distingue el inpainting de las máscaras diminutas de la v3 (AUROC 0.544 en C4). En el test final, con regiones más grandes, llega a 0.806, y el detector de inpainting v2 a 0.936.

## Cómo reproducir

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-lock.txt     # versiones fijas de la versión final
.venv/bin/python -m pip install --no-deps -e . -e ../uafeg
ln -s ../vehicle-claim-verification-baselines/.venv ../uafeg/.venv
```

Pruebas, comprobación de los benchmarks sin regenerarlos y objetivos de la versión final:

```bash
make test                                                     # tests de este repositorio
env -u PYTHONPATH .venv/bin/python scripts/build_benchmark_v3.py --check --verify-images
env -u PYTHONPATH .venv/bin/python scripts/build_test_final_externo.py check
make reproduce    # tablas LaTeX e informe de la versión final (se delega en ../uafeg)
make demo         # demo web de UAFEG
make hitl         # análisis de la revisión humana
```

Los scripts de auditoría escriben en `reports/`, que está fuera de git porque su contenido se regenera. Las mediciones que otros componentes leen viven en `data/qa/`. El segundo comando necesita las imágenes descargadas y no resuelve ninguna ambigüedad científica: superar una verificación estructural no cambia `READY_FOR_MODELS`.

## Revisión humana

La revisión con personas queda como trabajo futuro. La herramienta, las instrucciones y el paquete de 60 casos están en `uafeg` (`make hitl-app` y `uafeg/review/v2/INSTRUCCIONES_REVISORES.md`), y `make hitl` analiza las respuestas.

## Organización

| Ruta | Contenido |
|---|---|
| `src/schemas/` | `ClaimRecord`, `EvidencePacket` y tipos de evidencia |
| `src/data/` | Ingesta, manifests, particiones, generación de versiones y QA |
| `src/narrative/`, `src/damage/`, `src/forensic/` | Especialistas por modalidad |
| `src/fusion/` | Características y reglas del baseline B0 |
| `src/evaluation/`, `src/calibration/`, `src/uncertainty/`, `src/abstention/` | Métricas, probabilidades y decisión selectiva |
| `configs/` | Etiquetas, condiciones y versiones del benchmark |
| `data/` | Manifests versionados y mediciones de QA |
| `scripts/` | Descarga, construcción y auditoría |
| `demo/` | Demo local del benchmark |
| `tests/` | Pruebas de contrato, datos y controles anti-fuga |

### Scripts

| Script | Para qué |
|---|---|
| `fetch_hitl_pilot.py`, `prepare_hitl_pilot.py`, `fetch_hitl_full.py` | Descarga y preparación de las fotos HITL (con recibos SHA-256 en `data/`) |
| `build_claim_benchmark.py`, `build_benchmark_v2.py`, `build_benchmark_v3.py` | Construcción de las versiones del benchmark (v3 es la oficial) |
| `apply_v3_validity_criteria.py`, `check_splits.py` | Criterios de validez C2 a C5 y control de fugas entre particiones |
| `audit_benchmark_v2.py`, `audit_benchmark_v3_pixels.py`, `summarize_benchmark_qa.py`, `build_review_sample.py` | QA medida (salida en `reports/` y `data/qa/`) y muestra para revisión humana del benchmark |
| `prepare_damage_specialist_data.py`, `train_damage_specialist.py` | Datos y entrenamiento local del especialista visual (el final se entrenó en Kaggle) |
| `run_specialists.py`, `build_evidence_packets.py` | Especialistas, confiabilidad r y `EvidencePacket` |
| `create_demo_variants.py` | Variantes de la demo |
| `build_test_final_externo.py`, `audit_dataset_v2.py` | Test final externo sellado (CarDD) y auditoría automática del dataset (v2) |
| `nli_generalizacion_v2.py`, `augment_train_v2.py`, `forensic_inpaint_v2.py`, `build_evidence_packets_v2.py` | NLI v2, paráfrasis de train, detector de inpainting y EvidencePackets de la versión final |
| `kaggle/` | Kernels de Kaggle: YOLO v1, v2 y los barridos YOLO11, inferencia visual, TruFor, NLI v2, auditoría con MLLM y B8; empaquetado de datos (`stage_code.py`, `stage_v2.py`, `stage_variants.py`) |

Los protocolos que fijan reglas y no se regeneran están en la raíz: [el contrato experimental](EXPERIMENTAL_PROTOCOL.md), [el diseño estadístico](STATISTICAL_EVALUATION_PROTOCOL.md) y los protocolos de construcción del benchmark ([general](BENCHMARK_PROTOCOL.md) y [v2](BENCHMARK_V2_PROTOCOL.md)).

## Licencias

- Código: el repositorio todavía no declara una licencia; elegirla le corresponde a la autora.
- Datos: Humans in the Loop *Car Parts and Car Damages* (CC0 1.0) y CarDD (CC BY-NC 4.0, solo uso no comercial; ver `data/EXTERNAL_DATA.md`).
- Modelos de terceros: Ultralytics YOLO (AGPL-3.0), TruFor (licencia de investigación no comercial de GRIP-UNINA), xlm-roberta-large-xnli y mDeBERTa-v3 xnli (MIT), Qwen2.5-VL-7B-Instruct (Apache-2.0).

## Cómo citar

Ver la sección "Cómo citar" de [`uafeg/README.md`](../uafeg/README.md). Si usa el benchmark, cite también Humans in the Loop y CarDD (Wang, Li y Wu, IEEE T-ITS 2023).

