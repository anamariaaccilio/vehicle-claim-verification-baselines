# Verificación de reclamos vehiculares: datos, especialistas y evaluación

Este repositorio es la mitad de datos de mi tesis sobre UAFEG (*Uncertainty-Aware Forensic Evidence Graph*). El problema es decidir si un reclamo de seguro vehicular, formado por un relato escrito y una fotografía del daño, queda respaldado por su evidencia. La salida es una de tres etiquetas: `SUPPORTED` si la evidencia respalda el relato, `SUSPICIOUS` si hay contradicciones o señales de manipulación, e `INSUFFICIENT` si no alcanza para decidir. Sospechoso no significa fraude demostrado: significa que el caso merece revisión humana.

Aquí viven el benchmark, los contratos de datos, los especialistas por modalidad y las métricas. Los modelos están en el repositorio hermano [uafeg](../uafeg/README.md), que importa de aquí los esquemas y las métricas en lugar de duplicarlos.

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
    A --> C[Calibración elegida en validación]
    C --> AB[Decisión o abstención]
    AB --> EV[Evaluación e hipótesis]
    AB --> HR[Reporte de verificación humana]
```

Cada especialista describe lo que observa y el resultado se guarda en un `EvidencePacket`. La compuerta reduce el peso de las observaciones poco confiables; el agregador (repo `uafeg`) suma apoyo, contradicción y evidencia forense ponderados por g. La calibración y los umbrales de abstención se ajustan solo en validación.

## Cómo se reparten los dos repositorios

```mermaid
flowchart LR
    A[Repo A: contratos, benchmark, especialistas y métricas] -->|instalación editable| B[Repo B: grafo, UAFEG y comparadores]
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

**v3 es la versión oficial y está congelada** (9.275 reclamos sobre las 807 fuentes; `READY_FOR_MODELS = YES`, criterios de validez C2 a C5 aplicados: 552 reclamos AMBIGUOS conservados y analizados con y sin ellos). Las primeras versiones de los datos siguen firmadas en el lock como historia de los datos.

Las auditorías comprueban tres cosas antes de permitir entrenar:

- **Fuga entre particiones.** Se verifica que ninguna imagen ni grupo de duplicados aparezca en dos splits. Los duplicados exactos se agrupan por dHash antes de asignar la partición. En v3 no se detectaron pares duplicados ni near-duplicates bajo el umbral fijado.
- **Atajos lingüísticos.** El generador de narrativas se corrigió para compartir plantillas, prefijos y cierres entre etiquetas, de modo que la longitud o el estilo del texto no delaten la clase. El atajo no está eliminado: C1 y C5 siguen negando daños presentes, y falta un control de ausencia compatible adjudicado.
- **Etiquetas y metadatos fuera de las features.** `expected_label`, la condición, los identificadores y las rutas se conservan solo para trazabilidad y evaluación. Nunca entran al modelo, y hay tests que lo comprueban.

Dos limitaciones: muchas manipulaciones son muy pequeñas en proporción al área de la imagen, y la QA examinó también el test del benchmark v3 al diseñarlo. Por eso la evaluación confirmatoria se hizo en un test externo aparte (CarDD), sellado antes de abrirlo.

## Componentes y métodos

| Componente | Método | Referencia |
|---|---|---|
| Especialista narrativo | NLI por afirmación con `joeddav/xlm-roberta-large-xnli` ajustado en train (kernel `scripts/kaggle/k_v2_nli`) | Conneau et al., ACL 2020 |
| Especialista visual | YOLO11l-seg con aumentos, elegido entre cuatro YOLO11 por mAP50 de máscara en validación (kernels `scripts/kaggle/k_yolo_sweep_a` y `_b`) | Jocher et al., Ultralytics YOLO11 |
| Especialistas forenses | TruFor con pesos oficiales (`weights_only=True`) y un detector ligero de inpainting por inconsistencia de ruido local (`scripts/forensic_inpaint_v2.py`) | Guillaro et al., CVPR 2023 |
| Calidad de imagen | resolución × nitidez Laplaciana × exposición | -- |
| Confiabilidad r | medida en validación por especialista (`artifacts/packets/v2/reliability_v2.json`) | -- |
| Agregador, comparadores, calibración y abstención | UAFEG, DeepSets, late fusion; calibración elegida en validación; Learn then Test; bootstrap agrupado; Holm | repo `uafeg` |

### Especialistas medidos

| Especialista | Métrica | Valor |
|---|---|---|
| Narrativo | tipo de daño exacto / familia / polaridad, relatos de validación con frases nuevas (n = 198) | 1.000 / 1.000 / 1.000 |
| Visual YOLO11l-seg | máscara mAP50 / mAP50-95, validación | 0.153 / 0.078 |
| | caja mAP50 / mAP50-95, validación | 0.178 / 0.101 |
| TruFor | AUROC de edición local, validación | 0.711 |
| Detector de inpainting | AUROC de inpainting de regiones frente al original, validación | 0.812 |

Fuente `uafeg/results/final/especialistas.json`. El 1.000 del NLI se mide con frases nuevas, pero con el mismo vocabulario de daños que train.

Los scripts de los kernels de Kaggle están en `scripts/kaggle/` (las credenciales nunca se guardan;
se leen de la variable de entorno `KAGGLE_API_TOKEN`). Los datos externos y las licencias de los
modelos están registrados en [data/EXTERNAL_DATA.md](data/EXTERNAL_DATA.md).

## Resultados

Las cifras finales se calculan en el repositorio [`uafeg`](../uafeg/README.md). El test final externo tiene 349 fotos de CarDD y 4 461 reclamos y está sellado. Las tablas completas, con el archivo y el campo de cada cifra, están en `uafeg/docs/RESULTADOS_FINALES.md`.

| Sistema (test final externo) | PR-AUC Sospechoso [IC 95 %] | Falsas acusaciones en legítimos |
|---|---|---|
| UAFEG | 0.873 [0.865, 0.881] | 0.218 |
| late fusion corregida | 0.866 [0.859, 0.873] | 0.251 |
| DeepSets | 0.835 [0.826, 0.843] | 0.082 |
| late fusion | 0.669 [0.661, 0.679] | 0.456 |

Fuente `uafeg/results/final/resultados_completos.json` (ensemble de 3 semillas). Las hipótesis se registraron antes de abrir el test y se evaluaron con una semilla (`uafeg/results/final/evaluacion_final.json`): H1, H2 y H5 se cumplen, y H3 y H4 no. Late fusion tenía un error de estandarización en sus entradas que la rompe en el test final; con sus entradas recortadas al rango de train, sin reentrenar, queda cerca de UAFEG (`uafeg/docs/diagnostico_late_fusion.md`).

## Aportes de este repositorio

- **Benchmark v3 congelado**: 9 275 reclamos sobre 807 fotos reales, con 11 condiciones controladas, split por fuente sin fugas e imágenes verificadas por SHA-256. Train y validación de UAFEG salen de él, sin las 2 fuentes de validación con gemelo en train.
- **Test final externo sellado** con CarDD (`scripts/build_test_final_externo.py`, lock `benchmark_v2_test.lock.json`).
- **Contratos de datos** (`EvidencePacket`) que comparten todos los sistemas, más métricas y estadística comunes.
- **Especialistas reales y medidos**: NLI ajustado (`scripts/nli_generalizacion_v2.py`, `scripts/augment_train_v2.py`), YOLO11l-seg, TruFor, detector de inpainting, calidad de imagen y confiabilidad r medida en validación; EvidencePackets en `scripts/build_evidence_packets_v2.py`.
- **Auditoría automática del dataset** (`scripts/audit_dataset_v2.py`).

## Limitaciones

- Los reclamos son escenarios controlados sobre imágenes reales, no expedientes de una aseguradora.
- El especialista visual es débil: mAP50 de máscara de 0.153 en validación.
- Copiar y pegar y la edición combinada comparten las mismas imágenes editadas, y casi todas las ediciones locales del benchmark de train modifican menos del 0.5 % del área.
- Los relatos son plantillas en español. El NLI generaliza a frases nuevas, pero con el mismo vocabulario de daños.
- TruFor casi no distingue el inpainting de las máscaras diminutas del benchmark de train (AUROC 0.544 en validación). En el test final, con regiones más grandes, llega a 0.806, y el detector de inpainting a 0.936.

## Cómo reproducir

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-lock.txt     # versiones fijas
.venv/bin/python -m pip install --no-deps -e . -e ../uafeg
ln -s ../vehicle-claim-verification-baselines/.venv ../uafeg/.venv
```

Pruebas, comprobación de los benchmarks sin regenerarlos y objetivos finales:

```bash
make test                                                     # tests de este repositorio
env -u PYTHONPATH .venv/bin/python scripts/build_benchmark_v3.py --check --verify-images
env -u PYTHONPATH .venv/bin/python scripts/build_test_final_externo.py check
make reproduce    # tablas e informe (se delega en ../uafeg)
make demo         # demo web de UAFEG
make hitl         # análisis de la revisión humana
```

Los scripts de auditoría escriben en `reports/`, que está fuera de git porque su contenido se regenera. Las mediciones que otros componentes leen viven en `data/qa/`. El segundo comando necesita las imágenes descargadas y no resuelve ninguna ambigüedad científica: superar una verificación estructural no cambia `READY_FOR_MODELS`.

## Revisión humana

La evaluación con usuarios reales queda como trabajo futuro. La herramienta, las instrucciones y el paquete de 60 casos están en `uafeg` (`make hitl-app` y `uafeg/review/INSTRUCCIONES_REVISORES.md`), y `make hitl` analiza las respuestas.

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
| `audit_benchmark_v2.py`, `audit_benchmark_v3_pixels.py`, `summarize_benchmark_qa.py` | QA medida (salida en `reports/` y `data/qa/`) |
| `run_specialists.py`, `build_evidence_packets.py` | Funciones comunes de los especialistas, confiabilidad r y `EvidencePacket` (las usan los kernels y la CLI) |
| `create_demo_variants.py` | Variantes de la demo |
| `build_test_final_externo.py`, `audit_dataset_v2.py` | Test final externo sellado (CarDD) y auditoría automática del dataset |
| `nli_generalizacion_v2.py`, `augment_train_v2.py`, `forensic_inpaint_v2.py`, `build_evidence_packets_v2.py` | NLI ajustado, paráfrasis de train, detector de inpainting y EvidencePackets finales |
| `kaggle/` | Kernels de Kaggle: barridos YOLO11 (`k_yolo_sweep_*`, generados con `make_yolo_sweep.py`), inferencia visual, TruFor, NLI, auditoría automática con MLLM; empaquetado de datos (`stage_code.py`, `stage_v2.py`, `stage_variants.py`) |

Los protocolos que fijan reglas y no se regeneran están en la raíz: [el contrato experimental](EXPERIMENTAL_PROTOCOL.md) (firmado en el lock del benchmark), [el diseño estadístico](STATISTICAL_EVALUATION_PROTOCOL.md) y los protocolos de construcción de los datos ([general](BENCHMARK_PROTOCOL.md) y [v2](BENCHMARK_V2_PROTOCOL.md)).

## Licencias

- Código: licencia MIT (`LICENSE`), © 2026 Ana María Accilio Villanueva.
- Datos: conservan su licencia original y no quedan cubiertos por la licencia MIT.
  - Humans in the Loop, *Car Parts and Car Damages* (CC0 1.0): fotos de train y validación (https://humansintheloop.org/resources/datasets/car-parts-and-car-damages-dataset/).
  - CarDD (CC BY-NC 4.0, solo uso no comercial y con atribución): fotos del test final. Cita: Wang, X., Li, W. y Wu, Z. (2023). CarDD: A New Dataset for Vision-Based Car Damage Detection. *IEEE Transactions on Intelligent Transportation Systems*, 24(7). https://doi.org/10.1109/TITS.2023.3258480 Ver `data/EXTERNAL_DATA.md`.
- Modelos de terceros: Ultralytics YOLO (AGPL-3.0), TruFor (licencia de investigación no comercial de GRIP-UNINA), xlm-roberta-large-xnli (MIT), Qwen2.5-VL-7B-Instruct (Apache-2.0).

## Cómo citar

Accilio Villanueva, A. M. (2026). *Grafos de evidencia multimodal conscientes de incertidumbre para la verificación robusta de reclamos de seguros vehiculares*. Tesis de bachiller, Universidad de Ingeniería y Tecnología (UTEC), Lima. Asesora: Ariana Villegas Suárez. BibTeX en [`uafeg/README.md`](../uafeg/README.md#cómo-citar). Si usa el benchmark, cite también Humans in the Loop y CarDD (sección «Licencias»).
