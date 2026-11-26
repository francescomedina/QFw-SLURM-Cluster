cwlVersion: v1.2
class: Workflow
requirements:
  ScatterFeatureRequirement: {}
  SubworkflowFeatureRequirement: {}
  MultipleInputFeatureRequirement: {}
inputs:
  problem: Directory
  state: File
  sampler: File
  solver: File
  iterations: int
  completed_iterations: int
  fake_walkers:
    type: int
    default: 0
outputs:
  next_state:
    type: File
    outputSource: select/next_state
  iteration_number:
    type: int
    outputSource: select/iteration_number
steps:
  propose:
    run: propose.cwl
    in:
      problem: problem
      state: state
      fake_walkers: fake_walkers
    out:
    - requests
    - fake_requests
  evaluate:
    run: walker.cwl
    scatter: request
    in:
      request: propose/requests
      problem: problem
      sampler: sampler
      solver: solver
    out:
    - results
  evaluate_fake:
    run: walker.cwl
    scatter: request
    in:
      request: propose/fake_requests
      problem: problem
      sampler: sampler
      solver: solver
    out:
    - results
  select:
    run: select.cwl
    in:
      state: state
      results:
        source: [evaluate/results, evaluate_fake/results]
        linkMerge: merge_flattened
    out:
    - next_state
    - iteration_number
