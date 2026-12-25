# RISC-V Single-Cycle Processor

![Architecture](https://img.shields.io/badge/Architecture-Single_Cycle-blue)
![HDL](https://img.shields.io/badge/HDL-Verilog-orange)
![Simulation](https://img.shields.io/badge/Simulation-AMD_Vivado-red)
![Status](https://img.shields.io/badge/Status-In_Development-yellow)

## Project Overview

A modular 64-bit single-cycle RISC-V processor designed using Verilog HDL and verified through Vivado behavioral simulation. The project follows the Lecture 8 datapath, with the Main Control and ALU Control combined into one module. Physical FPGA deployment is not required.

**University:** Nile University — ITCS School  
**Course:** CSC311 — Introduction to Computer Architecture  
**Team:** Four members

## Architecture

The processor includes a Program Counter, Instruction Memory, Unified Control Unit, Register File, Immediate Generator, ALU, Branch Logic, Data Memory and the required multiplexers. Fetch, decode, execute, memory access and writeback are logical stages within one clock cycle, not a hardware pipeline.

| Property | Team design convention |
|---|---|
| Instruction width | 32 bits |
| Data, ALU and PC width | 64 bits |
| Registers | 32 × 64-bit; x0 is always zero |
| Clock | Rising edge |
| Reset | Synchronous active high |
| Memory | Default 256 instruction words and 256 data doublewords |
| HDL | Verilog |

See [the shared interface contract](docs/interface_contract.md) for exact ports, ALU codes and wiring conventions. These design conventions are for compatibility and are not additional instructor requirements.

## Instruction Scope

The official specification explicitly names the following instructions:

| Category | Instructions |
|---|---|
| R-type | add, sub, and, or, xor, sll, srl |
| I-type | addi, andi, ori, xori |
| Immediate shifts | slli, srli |
| Memory | ld, sd |
| Branches | beq, blt |

The specification is open-ended. Confirm any further required instructions against the instructor-provided test program and agree on the common subset before integration. The current Control Unit also decodes sra, slt, sltu, slti, sltiu, srai, bne, bge, bltu and bgeu; this does not establish that the complete CPU supports them yet.

## Team Responsibilities

| Task | Responsibility | Owner |
|---|---|---|
| 1 | ALU and arithmetic logic | Member 1 |
| 2 | Unified Control Unit and control truth table | Member 2 |
| 3 | Register File and Immediate Generator | Member 3 |
| 4 | Program Counter, Branch Logic and PC update | Member 4 |
| 5 | Instruction Memory, Data Memory and CPU integration | All members |

Each student provides their original Verilog implementation, a simple testbench and a clear module explanation.

## Repository Structure

```text
RISC-V-Single-Cycle-Processor/
├── rtl/                     # Verilog modules
├── tb/                      # Testbenches
├── programs/                # Assembly and machine code
├── vivado/                  # Local Vivado projects
├── docs/
│   ├── diagrams/
│   ├── individual_reports/
│   ├── waveforms/
│   ├── interface_contract.md
│   ├── control_truth_table.pdf
│   └── instruction_decoding_table.pdf
├── .gitignore
└── README.md
```

## Getting Started

```bash
git clone https://github.com/yossefelzoghby/RISC-V-Single-Cycle-Processor.git
cd RISC-V-Single-Cycle-Processor
```

Read `docs/interface_contract.md` before implementing your assigned task. Work directly on `main`, pull the latest changes before editing and stage only your own files. Coordinate any interface changes with the team. No feature branches or CI/CD setup are required.

Use Vivado to add RTL files as Design Sources and testbenches as Simulation Sources. Select the appropriate testbench as simulation top and run Behavioral Simulation. A RISC-V assembler can be used to generate machine code for the integrated processor.

## Project Status

- [x] Repository structure established.
- [x] Git ignore rules configured locally.
- [x] Updated shared interface contract prepared.
- [ ] Team confirms updated interfaces and instruction scope.
- [ ] Task 1: ALU — status not yet confirmed.
- [x] Task 2: Control Unit implementation, truth tables, testbench, module explanation and waveform evidence prepared. Twelve representative instruction intervals were manually verified in Vivado.
- [ ] Task 3: Register File and Immediate Generator — status not yet confirmed.
- [ ] Task 4: PC and Branch Logic — status not yet confirmed.
- [ ] Task 5: Memories and full CPU integration.
- [ ] Execute and document the instructor-provided test program.
- [ ] Complete group IEEE report and presentation.

## Final Submission

One team member submits the complete integrated CPU, machine-code memory file, simulation results (PC updates, instruction execution, register writes, ALU outputs, memory reads/writes and branching), IEEE-format PDF report and 10–15 minute presentation. The report must include an introduction, datapath diagram, design methodology, control truth table, module explanations, full simulation waveforms and conclusion. Use the instructor's `Conference-template-letter.doc` template.

Individual Verilog submissions must follow `NAME_ID_TASK_NO.v`. The complete project, report and presentation are due during the discussion week before finals. Confirm the exact date and packaging of tasks containing multiple modules with the instructor.

## Academic Integrity

All submitted work must be original. Do not copy external Verilog code or design files. Every member must understand and explain their implementation. Report only actual simulation results.
