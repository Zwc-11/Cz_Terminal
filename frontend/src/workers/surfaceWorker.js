/**
 * Surface Worker
 * 
 * WebWorker for off-main-thread processing of optimization sweep data:
 * - Pivoting results into surface grid
 * - Downsampling for large grids
 * - Interpolation for smooth surfaces
 */

// Message handler
self.onmessage = function (e) {
    const { type, payload } = e.data

    switch (type) {
        case 'PIVOT_TO_GRID':
            handlePivotToGrid(payload)
            break
        case 'DOWNSAMPLE':
            handleDownsample(payload)
            break
        case 'INTERPOLATE':
            handleInterpolate(payload)
            break
        default:
            self.postMessage({ type: 'ERROR', error: `Unknown message type: ${type}` })
    }
}

/**
 * Pivot flat results array into 2D surface grid
 */
function handlePivotToGrid({ results, axisA, axisB, metricKey }) {
    try {
        // Extract unique axis values
        const xSet = new Set()
        const ySet = new Set()
        const lookup = new Map()

        for (const row of results) {
            const x = row[axisA]
            const y = row[axisB]
            const z = row[metricKey]

            if (x !== undefined && y !== undefined && z !== undefined) {
                xSet.add(x)
                ySet.add(y)
                lookup.set(`${x}|${y}`, z)
            }
        }

        // Sort axis values
        const xValues = Array.from(xSet).sort((a, b) => Number(a) - Number(b))
        const yValues = Array.from(ySet).sort((a, b) => Number(a) - Number(b))

        // Build Z matrix
        const z = []
        for (const y of yValues) {
            const row = []
            for (const x of xValues) {
                const value = lookup.get(`${x}|${y}`)
                row.push(value !== undefined ? Number(value) : null)
            }
            z.push(row)
        }

        self.postMessage({
            type: 'PIVOT_RESULT',
            payload: {
                x: xValues,
                y: yValues,
                z,
                kind: 'surface'
            }
        })
    } catch (error) {
        self.postMessage({ type: 'ERROR', error: error.message })
    }
}

/**
 * Downsample surface grid to target resolution
 */
function handleDownsample({ surface, maxPoints }) {
    try {
        const { x, y, z } = surface

        if (!z || z.length === 0) {
            self.postMessage({ type: 'DOWNSAMPLE_RESULT', payload: surface })
            return
        }

        const zRows = z.length
        const zCols = z[0]?.length || 0
        const totalPoints = zRows * zCols

        if (totalPoints <= maxPoints * maxPoints) {
            self.postMessage({ type: 'DOWNSAMPLE_RESULT', payload: surface })
            return
        }

        // Calculate step sizes
        const stepY = Math.ceil(zRows / maxPoints)
        const stepX = Math.ceil(zCols / maxPoints)

        // Downsample Z
        const newZ = []
        const newY = []
        for (let i = 0; i < zRows; i += stepY) {
            const row = z[i]
            if (Array.isArray(row)) {
                const newRow = []
                for (let j = 0; j < row.length; j += stepX) {
                    newRow.push(row[j])
                }
                newZ.push(newRow)
            }
            if (y && y[i] !== undefined) newY.push(y[i])
        }

        // Downsample X
        const newX = []
        if (x) {
            for (let j = 0; j < x.length; j += stepX) {
                newX.push(x[j])
            }
        }

        self.postMessage({
            type: 'DOWNSAMPLE_RESULT',
            payload: {
                x: newX,
                y: newY,
                z: newZ,
                kind: surface.kind
            }
        })
    } catch (error) {
        self.postMessage({ type: 'ERROR', error: error.message })
    }
}

/**
 * Bilinear interpolation to fill gaps in sparse grids
 */
function handleInterpolate({ surface }) {
    try {
        const { z } = surface
        if (!z || z.length === 0) {
            self.postMessage({ type: 'INTERPOLATE_RESULT', payload: surface })
            return
        }

        // Simple nearest-neighbor fill for null values
        const newZ = z.map((row, i) =>
            row.map((val, j) => {
                if (val !== null && val !== undefined && !Number.isNaN(val)) {
                    return val
                }
                // Find nearest non-null value
                const neighbors = []
                if (i > 0 && z[i - 1][j] !== null) neighbors.push(z[i - 1][j])
                if (i < z.length - 1 && z[i + 1] && z[i + 1][j] !== null) neighbors.push(z[i + 1][j])
                if (j > 0 && row[j - 1] !== null) neighbors.push(row[j - 1])
                if (j < row.length - 1 && row[j + 1] !== null) neighbors.push(row[j + 1])

                if (neighbors.length > 0) {
                    return neighbors.reduce((a, b) => a + b, 0) / neighbors.length
                }
                return 0
            })
        )

        self.postMessage({
            type: 'INTERPOLATE_RESULT',
            payload: { ...surface, z: newZ }
        })
    } catch (error) {
        self.postMessage({ type: 'ERROR', error: error.message })
    }
}
